// Saturation, stereo tools, pitch shift and tuner.
#include <complex>
#include <cstring>
#include "core/analyse.h"
#include "core/resample.h"
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {

// Four times oversampling with a linear-phase filter; the dry path waits as
// long, so mixing the two does not comb.
class Saturator : public Builtin {
    enum P { Drive, Shape, Bias, Tone, Out, Mix };
    static constexpr int kO = 4, kT = 64;
public:
    Saturator() : Builtin("saturator", "Saturation", "Distortion", false, {
        {ParamSpec::Linear, "drive", "Drive", "", "dB", 0, 40, 8, {}},
        {ParamSpec::Choice, "shape", "Character", "", "", 0, 3, 0, {"Tape", "Tube", "Transistor", "Fold"}},
        {ParamSpec::Linear, "bias", "Warmth", "", "%", 0, 100, 20, {}},
        {ParamSpec::Log, "tone", "High cut", "", "Hz", 1000, 20000, 16000, {}},
        {ParamSpec::Linear, "output", "Output gain", "", "dB", -36, 12, -4, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 100, {}},
    }, {{"Warm tape", {}}, {"Tube edge", {{"shape", 1}, {"drive", 16}, {"output", -9}, {"bias", 50}}}, {"Distortion", {{"shape", 2}, {"drive", 32}, {"output", -16}, {"tone", 6000}}}}) {}
    int latency() const override { return (kT - 4) / kO; }     // both filters together: 60 samples at 4x
protected:
    void setup() override {
        double s = 0;
        for (int i = 0; i < kT; ++i) {
            // Centred on tap 30, so the round trip is a whole number of samples.
            double d = i - 30, u = d / 31;
            double w = std::fabs(u) >= 1 ? 0 : besselI0(8 * std::sqrt(1 - u * u)) / besselI0(8), x = kPi * d / kO * 0.92;
            h_[i] = (float)(w * (d == 0 ? 1 : std::sin(x) / x));
            s += h_[i];
        }
        for (auto& c : h_) c = (float)(c / s);
        for (Ramp* r : {&dr_, &bi_, &ou_, &mx_, &sh_}) r->setTime(sr_, 20);
        tone_.setTime(40, sr_ / 16);
    }
    void clear() override {
        memset(up_, 0, sizeof up_); memset(dn_, 0, sizeof dn_); memset(dry_, 0, sizeof dry_);
        w_ = 0; dw_ = 0; dc_[0] = dc_[1] = 0;
        dr_.snap((float)dbToGain(val(Drive))); bi_.snap(val(Bias) / 100); ou_.snap((float)dbToGain(val(Out))); mx_.snap(val(Mix) / 100); sh_.snap(1);
        shape_ = old_ = choice(Shape); tone_.snap(std::log2(val(Tone))); set_ = 0;
        for (auto& f : f_) f.clear();
        for (auto& f : f_) f.set(Svf::LowPass, val(Tone), 0.707, 0, sr_);
    }
    void changed() override {
        dr_.set((float)dbToGain(val(Drive))); bi_.set(val(Bias) / 100); ou_.set((float)dbToGain(val(Out))); mx_.set(val(Mix) / 100);
        if (choice(Shape) != shape_) { old_ = shape_; shape_ = choice(Shape); sh_.snap(0); sh_.set(1); }
        tone_.target = std::log2(val(Tone));
    }
    static inline float curve(int s, float x) {
        switch (s) {
        case 0: return std::tanh(x);
        case 1: return x >= 0 ? 1 - std::exp(-x) : (std::exp(0.7f * x) - 1) / 0.7f;
        case 2: { float a = std::fabs(x); return a < 1 ? x - x * a * a * 0.33333f * 1.0f : (x > 0 ? 0.66667f : -0.66667f); }
        default: return std::sin(x);
        }
    }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        for (int i = 0; i < n; ++i) {
            if (set_ == 0) { set_ = 16; if (tone_.step()) for (auto& f : f_) f.set(Svf::LowPass, std::exp2(tone_.cur), 0.707, 0, sr_); }
            --set_;
            float d = dr_.next(), b = bi_.next() * 0.6f, o = ou_.next(), m = mx_.next(), xf = sh_.next();
            size_t w = w_++ & 31, dw = dw_;
            dw_ = (dw_ + kO) & (kT * 2 - 1);
            for (int c = 0; c < 2; ++c) {
                up_[c][w] = in[c][i];
                for (int k = 0; k < kO; ++k) {
                    float x = 0;
                    for (int j = 0; j < kT / kO; ++j) x += h_[j * kO + k] * up_[c][(w - (size_t)j) & 31];
                    x = x * kO * d + b;
                    float y = curve(shape_, x) - curve(shape_, b);
                    if (xf < 1) y = (curve(old_, x) - curve(old_, b)) * (1 - xf) + y * xf;
                    dn_[c][(dw + (size_t)k) & (kT * 2 - 1)] = y;
                }
                float y = 0;
                // The newest sample to use is the first of this group: 30 + 30 taps make 15 samples.
                for (int j = 0; j < kT; ++j) y += h_[j] * dn_[c][(dw - (size_t)j) & (kT * 2 - 1)];
                dc_[c] += (y - dc_[c]) * 0.0004f;                 // the warmth leaves an offset behind
                y = (float)f_[c].run(y - dc_[c]) * o;
                dry_[c][w] = in[c][i];
                out[c][i] = dry_[c][(w - (size_t)latency()) & 31] * (1 - m) + y * m;
            }
        }
    }
private:
    float h_[kT], up_[2][32], dn_[2][kT * 2], dry_[2][32], dc_[2] = {0, 0};
    size_t w_ = 0, dw_ = 0;
    int shape_ = 0, old_ = 0, set_ = 0;
    Ramp dr_, bi_, ou_, mx_, sh_;
    Glide tone_;
    Svf f_[2];
};

class StereoTool : public Builtin {
    enum P { Gain, Balance, Width, BassMono, Source, FlipL, FlipR };
public:
    StereoTool() : Builtin("stereo", "Stereo tools", "Tools", false, {
        {ParamSpec::Linear, "gain", "Gain", "", "dB", -60, 24, 0, {}},
        {ParamSpec::Linear, "balance", "Balance", "", "%", -100, 100, 0, {}},
        {ParamSpec::Linear, "width", "Width", "", "%", 0, 200, 100, {}},
        {ParamSpec::Log, "bassMono", "Mono below", "", "Hz", 10, 500, 10, {}},
        {ParamSpec::Choice, "source", "Channels", "", "", 0, 5, 0, {"Stereo", "Swapped", "Mono", "Left only", "Right only", "Side only"}},
        {ParamSpec::Switch, "invertLeft", "Invert left", "", "", 0, 1, 0, {}},
        {ParamSpec::Switch, "invertRight", "Invert right", "", "", 0, 1, 0, {}},
    }, {{"Neutral", {}}, {"Mono", {{"source", 2}}}, {"Wide", {{"width", 150}, {"bassMono", 120}}}}) {}
protected:
    void setup() override { for (auto& r : m_) r.setTime(sr_, 20); bm_.setTime(sr_, 20); }
    void goals(float* g) {
        static const float src[6][4] = {{1, 0, 0, 1}, {0, 1, 1, 0}, {.5f, .5f, .5f, .5f}, {1, 0, 1, 0}, {0, 1, 0, 1}, {.5f, -.5f, .5f, -.5f}};
        const float* s = src[choice(Source)];
        float w = val(Width) / 100, a = 0.5f * (1 + w), b = 0.5f * (1 - w), gn = (float)dbToGain(val(Gain)), bal = val(Balance) / 100;
        float gl = gn * std::min(1.0f, 1 - bal) * (val(FlipL) > 0.5f ? -1 : 1), gr = gn * std::min(1.0f, 1 + bal) * (val(FlipR) > 0.5f ? -1 : 1);
        g[0] = (a * s[0] + b * s[2]) * gl; g[1] = (a * s[1] + b * s[3]) * gl;
        g[2] = (b * s[0] + a * s[2]) * gr; g[3] = (b * s[1] + a * s[3]) * gr;
        hp_.setHz(val(BassMono), sr_);
        hp2_.setHz(val(BassMono), sr_);
    }
    void clear() override { float g[4]; goals(g); for (int i = 0; i < 4; ++i) m_[i].snap(g[i]); bm_.snap(val(BassMono) > 10.5f ? 1.0f : 0.0f); hp_.z = hp2_.z = 0; }
    void changed() override { float g[4]; goals(g); for (int i = 0; i < 4; ++i) m_[i].set(g[i]); bm_.set(val(BassMono) > 10.5f ? 1.0f : 0.0f); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        for (int i = 0; i < n; ++i) {
            float l = in[0][i], r = in[1][i], b = bm_.next(), side = 0.5f * (l - r), low = side - hp2_.hp(hp_.hp(side));
            if (b > 0) { l -= low * b; r += low * b; }
            float a = m_[0].next(), c = m_[1].next(), d = m_[2].next(), e = m_[3].next();
            out[0][i] = l * a + r * c;
            out[1][i] = l * d + r * e;
        }
    }
private:
    Ramp m_[4], bm_;
    OnePole hp_, hp2_;
};

// In-place radix-2 transform.
struct Fft {
    int n = 0;
    std::vector<std::complex<float>> tw;
    std::vector<int> rev;
    void prepare(int size) {
        n = size;
        tw.resize((size_t)n / 2);
        for (int i = 0; i < n / 2; ++i) tw[(size_t)i] = std::polar(1.0f, (float)(-2 * kPi * i / n));
        rev.resize((size_t)n);
        int bits = 0;
        while (1 << bits < n) ++bits;
        for (int i = 0; i < n; ++i) { int r = 0; for (int b = 0; b < bits; ++b) if (i >> b & 1) r |= 1 << (bits - 1 - b); rev[(size_t)i] = r; }
    }
    void run(std::complex<float>* x, bool inverse) const {
        for (int i = 0; i < n; ++i) if (rev[(size_t)i] > i) std::swap(x[i], x[rev[(size_t)i]]);
        for (int len = 2; len <= n; len <<= 1) {
            int h = len / 2, st = n / len;
            for (int i = 0; i < n; i += len)
                for (int k = 0; k < h; ++k) {
                    std::complex<float> w = tw[(size_t)(k * st)];
                    if (inverse) w = std::conj(w);
                    float re = x[i + k + h].real() * w.real() - x[i + k + h].imag() * w.imag(), im = x[i + k + h].real() * w.imag() + x[i + k + h].imag() * w.real();
                    std::complex<float> v(re, im), u = x[i + k];
                    x[i + k] = u + v;
                    x[i + k + h] = u - v;
                }
        }
    }
};

// Pitch shifter after Laroche and Dolson (1999): each spectral peak is moved as
// a whole and its phase turned on, so tones stay tones and quarter tones exact.
class PitchShift : public Builtin {
    enum P { Semi, Cents, Mix };
    static constexpr int kN = 2048, kHop = 512;
    using C = std::complex<float>;
public:
    PitchShift() : Builtin("pitchshift", "Pitch shift", "Pitch", false, {
        {ParamSpec::Linear, "semitones", "Semitones", "", "semitones", -24, 24, 0, {}},
        {ParamSpec::Linear, "cents", "Cents", "", "cents", -100, 100, 0, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 100, {}},
    }, {{"No change", {}}, {"Quarter tone up", {{"cents", 50}}}, {"Quarter tone down", {{"cents", -50}}}, {"Octave down", {{"semitones", -12}}}, {"Fifth above, mixed", {{"semitones", 7}, {"mix", 50}}}}) {}
    int latency() const override { return kN; }
    double tailSeconds() const override { return 0.1; }
protected:
    void setup() override {
        fft_.prepare(kN);
        win_.resize(kN);
        for (int i = 0; i < kN; ++i) win_[(size_t)i] = (float)(0.5 - 0.5 * std::cos(2 * kPi * i / kN));
        for (auto& v : in_) v.assign(kN, 0);
        for (auto& v : ov_) v.assign(kN, 0);
        x_.resize(kN); y_.resize(kN); mag_.resize(kN / 2 + 1); ph_.resize(kN / 2 + 1); nph_.resize(kN / 2 + 1);
        mix_.setTime(sr_, 20);
        c_.setTime(sr_, 30);
    }
    void clear() override {
        for (auto& v : in_) std::fill(v.begin(), v.end(), 0.0f);
        for (auto& v : ov_) std::fill(v.begin(), v.end(), 0.0f);
        std::fill(ph_.begin(), ph_.end(), C(1, 0));
        w_ = 0; mix_.snap(val(Mix) / 100);
    }
    void changed() override { mix_.set(val(Mix) / 100); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        for (int i = 0; i < n; ++i) {
            size_t p = w_ & (kN - 1);
            float m = mix_.next(), d[2] = {in_[0][p], in_[1][p]};     // kN samples old
            for (int c = 0; c < 2; ++c) {
                in_[c][p] = in[c][i];
                out[c][i] = d[c] * (1 - m) + ov_[c][p] * m;
                ov_[c][p] = 0;
            }
            if ((++w_ & (kHop - 1)) == 0) frame();
        }
    }
    // Both channels go through one complex transform and share the phase turns,
    // which keeps the stereo picture.
    void frame() {
        double ratio = centsToRatio(std::round(val(Semi)) * 100 + val(Cents));
        for (int i = 0; i < kN; ++i) { size_t q = (w_ + (size_t)i) & (kN - 1); x_[(size_t)i] = C(in_[0][q] * win_[(size_t)i], in_[1][q] * win_[(size_t)i]); }
        fft_.run(x_.data(), false);
        const int H = kN / 2;
        for (int k = 0; k <= H; ++k) mag_[(size_t)k] = std::norm(x_[(size_t)k]) + std::norm(x_[(size_t)((kN - k) & (kN - 1))]);
        std::fill(y_.begin(), y_.end(), C(0, 0));
        std::fill(nph_.begin(), nph_.end(), C(0, 0));
        int from = 0, k = 1;
        while (from <= H) {
            // Next peak: larger than two neighbours on each side.
            int pk = -1;
            for (; k < H - 1; ++k) if (mag_[(size_t)k] > mag_[(size_t)k - 1] && mag_[(size_t)k] >= mag_[(size_t)k + 1] && (k < 2 || mag_[(size_t)k] > mag_[(size_t)k - 2]) && mag_[(size_t)k] >= mag_[(size_t)k + 2]) { pk = k; break; }
            int to = H;
            if (pk < 0) pk = std::min(H, std::max(from, 1));
            else {
                // Its region ends at the valley before the following peak.
                int q = pk + 1;
                for (; q < H - 1; ++q) if (mag_[(size_t)q] > mag_[(size_t)q - 1] && mag_[(size_t)q] >= mag_[(size_t)q + 1] && mag_[(size_t)q] > mag_[(size_t)q - 2] && mag_[(size_t)q] >= mag_[(size_t)q + 2] && q > pk + 1) break;
                if (q < H - 1) { to = pk; for (int j = pk; j < q; ++j) if (mag_[(size_t)j] < mag_[(size_t)to]) to = j; }
                k = pk + 1;
            }
            // Exact frequency of the peak: for a Hann window the ratio of the two
            // largest bins gives the distance from the bin without any bias.
            float a = mag_[(size_t)std::max(0, pk - 1)], b = mag_[(size_t)pk], c = mag_[(size_t)std::min(H, pk + 1)];
            double al = b > 0 ? std::sqrt(std::max(a, c) / b) : 0, fr = pk + clamp((2 * al - 1) / (al + 1), 0.0, 0.5) * (c >= a ? 1 : -1), sh = fr * (ratio - 1);
            int is = (int)std::lround(sh);
            C turn = ph_[(size_t)pk] * std::polar(1.0f, (float)std::remainder(2 * kPi * sh * kHop / kN, 2 * kPi));
            // Half the window's length is where the frame is centred; an integer shift
            // of bins turns the phase there, the fraction is made by the turning alone.
            for (int j = from; j <= to; ++j) {
                nph_[(size_t)j] = turn;
                int t = j + is;
                if (t <= 0 || t >= H) continue;
                C z = turn * ((is & 1) ? -1.0f : 1.0f);
                y_[(size_t)t] += x_[(size_t)j] * z;
                y_[(size_t)(kN - t)] += x_[(size_t)((kN - j) & (kN - 1))] * std::conj(z);
            }
            from = to + 1;
            if (k < from) k = std::max(1, from - 1);
            if (to == H) break;
        }
        // Unit length again, or rounding would let the level drift.
        for (int j = 0; j <= H; ++j) { float l = std::abs(nph_[(size_t)j]); ph_[(size_t)j] = l > 0.5f ? nph_[(size_t)j] / l : C(1, 0); }
        fft_.run(y_.data(), true);
        const float g = 1.0f / kN / 1.5f;           // four overlapping squared Hann windows add up to 1.5
        for (int i = 0; i < kN; ++i) {
            size_t q = (w_ + (size_t)i) & (kN - 1);
            ov_[0][q] += y_[(size_t)i].real() * win_[(size_t)i] * g;
            ov_[1][q] += y_[(size_t)i].imag() * win_[(size_t)i] * g;
        }
    }
private:
    Fft fft_;
    std::vector<float> win_, in_[2], ov_[2], mag_;
    std::vector<C> x_, y_, ph_, nph_;
    size_t w_ = 0;
    Ramp mix_, c_;
};

// The sound passes unchanged; the last part of it is measured whenever the
// reading is asked for, on the main thread.
class Tuner : public Builtin {
    enum P { Ref, Mute };
    static constexpr int kB = 8192;
public:
    Tuner() : Builtin("tuner", "Tuner", "Tools", false, {
        {ParamSpec::Linear, "reference", "Reference A", "", "Hz", 400, 480, 440, {}},
        {ParamSpec::Switch, "mute", "Mute while tuning", "", "", 0, 1, 0, {}},
    }) { for (auto& x : buf_) x.store(0, std::memory_order_relaxed); }
    std::vector<ParamInfo> params() override {
        auto v = Builtin::params();
        const char* n[3][3] = {{"note", "Note", ""}, {"deviation", "Deviation", "cents"}, {"frequency", "Frequency", "Hz"}};
        for (uint32_t i = 0; i < 3; ++i) { ParamInfo p; p.index = 2 + i; p.id = n[i][0]; p.name = n[i][1]; p.unit = n[i][2]; p.group = "Reading"; p.readOnly = true; p.automatable = false; v.push_back(p); }
        return v;
    }
    double getParam(uint32_t i) override {
        if (i < 2) return Builtin::getParam(i);
        double hz = measure();
        if (hz <= 0) return 0;
        double k = key(hz);
        if (i == 2) return clamp(std::round(k), 1.0, 127.0) / 127;
        if (i == 3) return (k - std::round(k)) + 0.5;
        return clamp(std::log2(hz / 20) / 10, 0.0, 1.0);
    }
    std::string paramText(uint32_t i, double v) override {
        if (i < 2) return Builtin::paramText(i, v);
        if (v <= 0) return "no clear note";
        if (i == 2) { static const char* n[12] = {"C", "C sharp", "D", "E flat", "E", "F", "F sharp", "G", "A flat", "A", "B flat", "B"}; int k = (int)std::lround(v * 127); return std::string(n[k % 12]) + " " + std::to_string(k / 12 - 1); }
        if (i == 3) { int c = (int)std::lround((v - 0.5) * 100); return c == 0 ? "exact" : std::to_string(std::abs(c)) + (c > 0 ? " cents sharp" : " cents flat"); }
        char b[32];
        snprintf(b, sizeof b, "%.1f Hz", 20 * std::exp2(v * 10));
        return b;
    }
protected:
    void setup() override { gain_.setTime(sr_, 10); }
    void clear() override { gain_.snap(val(Mute) > 0.5f ? 0.0f : 1.0f); }
    void changed() override { gain_.set(val(Mute) > 0.5f ? 0.0f : 1.0f); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        size_t w = w_.load(std::memory_order_relaxed);
        for (int i = 0; i < n; ++i) {
            buf_[w++ & (kB - 1)].store(0.5f * (in[0][i] + in[1][i]), std::memory_order_relaxed);
            float g = gain_.next();
            out[0][i] = in[0][i] * g; out[1][i] = in[1][i] * g;
        }
        w_.store(w, std::memory_order_release);
    }
private:
    double key(double hz) const { return 69 + 12 * std::log2(hz / spec_[Ref].toValue(const_cast<Tuner*>(this)->Builtin::getParam(Ref))); }
    double measure() {
        std::vector<float> x(kB);
        size_t w = w_.load(std::memory_order_acquire);
        for (size_t i = 0; i < kB; ++i) x[i] = buf_[(w + i) & (kB - 1)].load(std::memory_order_relaxed);
        return pitchOf(x.data(), kB, sr_);
    }
    std::atomic<float> buf_[kB];
    std::atomic<size_t> w_{0};
    Ramp gain_;
};
}  // namespace
std::unique_ptr<Builtin> makeSaturator() { return std::make_unique<Saturator>(); }
std::unique_ptr<Builtin> makeStereo() { return std::make_unique<StereoTool>(); }
std::unique_ptr<Builtin> makePitchShift() { return std::make_unique<PitchShift>(); }
std::unique_ptr<Builtin> makeTuner() { return std::make_unique<Tuner>(); }
}  // namespace mq
