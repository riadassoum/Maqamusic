// Reverb and delay.
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {

// Feedback delay network with sixteen lines and a Hadamard matrix. The gain
// and damping of each line follow from its length, so the decay time is the
// one asked for at every size.
class Reverb : public Builtin {
    enum P { Decay, Size, Damp, Low, Pre, LoCut, HiCut, Width, Mix };
    static constexpr int kL = 16;
public:
    Reverb() : Builtin("reverb", "Reverb", "Space", false, {
        {ParamSpec::Log, "decay", "Decay time", "", "s", 0.2, 20, 1.8, {}},
        {ParamSpec::Linear, "size", "Room size", "", "%", 10, 100, 60, {}},
        {ParamSpec::Linear, "damping", "High damping", "", "%", 0, 100, 45, {}},
        {ParamSpec::Linear, "bass", "Bass decay", "", "%", 30, 200, 100, {}},
        {ParamSpec::Linear, "predelay", "Pre-delay", "", "ms", 0, 250, 15, {}},
        {ParamSpec::Log, "lowcut", "Low cut", "", "Hz", 20, 1000, 120, {}},
        {ParamSpec::Log, "highcut", "High cut", "", "Hz", 1000, 20000, 12000, {}},
        {ParamSpec::Linear, "width", "Width", "", "%", 0, 100, 100, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 25, {}},
    }, {
        {"Hall", {{"decay", 2.4}, {"size", 80}, {"predelay", 25}}},
        {"Room", {{"decay", 0.8}, {"size", 35}, {"predelay", 6}, {"damping", 55}, {"mix", 20}}},
        {"Small room", {{"decay", 0.5}, {"size", 25}, {"predelay", 3}, {"damping", 60}, {"mix", 20}}},
        {"Studio", {{"decay", 0.9}, {"size", 40}, {"predelay", 8}, {"mix", 18}}},
        {"Mosque", {{"decay", 5.5}, {"size", 100}, {"predelay", 45}, {"damping", 35}, {"bass", 120}, {"mix", 35}}},
        {"Plate", {{"decay", 1.6}, {"size", 35}, {"predelay", 0}, {"damping", 15}, {"lowcut", 200}}},
        {"Only the reverb, for a send", {{"decay", 2.2}, {"size", 75}, {"predelay", 20}, {"mix", 100}}},
    }) {}
    double tailSeconds() const override { return 20; }
protected:
    void setup() override {
        size_t n = 1;
        while (n < (size_t)(sr_ * 0.16)) n <<= 1;
        for (auto& l : line_) l.assign(n, 0.0f);
        mask_ = n - 1;
        n = 1;
        while (n < (size_t)(sr_ * 0.27) + 8) n <<= 1;
        for (auto& p : pre_) p.assign(n, 0.0f);
        pmask_ = n - 1;
        for (int c = 0; c < 2; ++c) for (int k = 0; k < 4; ++k) {
            static const double ms[2][4] = {{4.77, 3.59, 12.73, 9.31}, {4.93, 3.43, 12.17, 9.67}};
            ap_[c][k].assign((size_t)(ms[c][k] * sr_ / 1000), 0.0f);
            apPos_[c][k] = 0;
        }
        mix_.setTime(sr_, 20); width_.setTime(sr_, 20);
        preT_.setTime(80, sr_); size_.setTime(150, sr_ / 32);
    }
    void clear() override {
        for (auto& l : line_) std::fill(l.begin(), l.end(), 0.0f);
        for (auto& p : pre_) std::fill(p.begin(), p.end(), 0.0f);
        for (auto& c : ap_) for (auto& a : c) std::fill(a.begin(), a.end(), 0.0f);
        for (int i = 0; i < kL; ++i) { hi_[i] = lo_[i] = 0; ph_[i] = i * 0.39; }
        w_ = 0;
        for (auto& f : cut_) { f[0].clear(); f[1].clear(); }
        mix_.snap(val(Mix) / 100); width_.snap(val(Width) / 100);
        preT_.snap(val(Pre) * sr_ / 1000); size_.snap(val(Size) / 100);
        step_ = 0;
        coef();
        for (int i = 0; i < kL; ++i) { cg_[i] = g_[i]; cgh_[i] = gh_[i]; cgl_[i] = gl_[i]; tap_[i] = 0; }
    }
    void changed() override {
        mix_.set(val(Mix) / 100); width_.set(val(Width) / 100);
        preT_.target = val(Pre) * sr_ / 1000; size_.target = val(Size) / 100;
        for (auto& f : cut_) { f[0].set(Svf::HighPass, val(LoCut), 0.707, 0, sr_); f[1].set(Svf::LowPass, val(HiCut), 0.707, 0, sr_); }
        coef();
    }
    void coef() {
        static const double ms[kL] = {31.7, 34.9, 37.3, 41.9, 45.1, 49.7, 53.9, 58.3, 62.9, 67.1, 71.9, 77.3, 82.7, 88.1, 94.3, 101.9};
        double s = 0.15 + 0.85 * size_.cur, t = val(Decay), th = t * (1 - 0.9 * val(Damp) / 100), tl = t * val(Low) / 100;
        for (int i = 0; i < kL; ++i) {
            len_[i] = (float)(ms[i] * s * sr_ / 1000);
            double sec = ms[i] * s / 1000;
            g_[i] = (float)std::pow(10.0, -3 * sec / t);
            gh_[i] = (float)std::pow(10.0, -3 * sec / std::max(0.05, th));
            gl_[i] = (float)std::pow(10.0, -3 * sec / std::max(0.05, tl));
        }
        kh_ = (float)(1 - std::exp(-2 * kPi * 4000 / sr_));
        kl_ = (float)(1 - std::exp(-2 * kPi * 200 / sr_));
        for (int i = 0; i < kL; ++i) dph_[i] = 2 * kPi * (0.31 + 0.053 * i) / sr_;
    }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        for (int i = 0; i < n; ++i) {
            if (step_ == 0) {
                step_ = 32;
                if (size_.step()) coef();
                for (int k = 0; k < kL; ++k) {
                    cg_[k] += (g_[k] - cg_[k]) * 0.03f; cgh_[k] += (gh_[k] - cgh_[k]) * 0.03f; cgl_[k] += (gl_[k] - cgl_[k]) * 0.03f;
                }
                for (int k = 0; k < kL; ++k) {
                    ph_[k] += dph_[k] * 32;
                    if (ph_[k] > 2 * kPi) ph_[k] -= 2 * kPi;
                    float t = len_[k] + (float)(std::sin(ph_[k]) * sr_ * 0.00012);
                    if (tap_[k] == 0) tap_[k] = t;
                    dtap_[k] = (t - tap_[k]) / 32;
                }
            }
            --step_;
            pre_[0][w_ & pmask_] = in[0][i];
            pre_[1][w_ & pmask_] = in[1][i];
            preT_.step();
            size_t ip = (size_t)preT_.cur;
            float fp = (float)(preT_.cur - (double)ip), x[2];
            for (int c = 0; c < 2; ++c) {
                x[c] = pre_[c][(w_ - ip) & pmask_] * (1 - fp) + pre_[c][(w_ - ip - 1) & pmask_] * fp;
                x[c] = (float)cut_[c][1].run(cut_[c][0].run(x[c]));
                for (int k = 0; k < 4; ++k) {
                    auto& a = ap_[c][k];
                    size_t& p = apPos_[c][k];
                    float d = a[p], v = x[c] - 0.62f * d;
                    a[p] = v;
                    x[c] = d + 0.62f * v;
                    if (++p == a.size()) p = 0;
                }
            }
            float y[kL];
            for (int k = 0; k < kL; ++k) {
                tap_[k] += dtap_[k];
                size_t it = (size_t)tap_[k];
                float f = tap_[k] - (float)it;
                const float* l = line_[k].data();
                float d = l[(w_ - it) & mask_] * (1 - f) + l[(w_ - it - 1) & mask_] * f;
                // Split at 200 Hz and 4 kHz; each part decays at its own rate.
                hi_[k] += kh_ * (d - hi_[k]);
                lo_[k] += kl_ * (d - lo_[k]);
                y[k] = lo_[k] * cgl_[k] + (hi_[k] - lo_[k]) * cg_[k] + (d - hi_[k]) * cgh_[k];
            }
            float l = 0, r = 0;
            for (int k = 0; k < kL; k += 2) { float s = (k & 4) ? -1.0f : 1.0f; l += s * y[k]; r += s * y[k + 1]; }
            for (int h = 1; h < kL; h <<= 1)
                for (int a = 0; a < kL; a += 2 * h)
                    for (int b = a; b < a + h; ++b) { float p = y[b], q = y[b + h]; y[b] = p + q; y[b + h] = p - q; }
            for (int k = 0; k < kL; ++k) line_[k][w_ & mask_] = y[k] * 0.25f + ((k & 1) ? x[1] : x[0]) * ((k & 2) ? -0.35f : 0.35f);
            ++w_;
            float wd = width_.next(), m = mix_.next(), mid = 0.5f * (l + r), sd = 0.5f * (l - r) * wd;
            // Equal at half: the dry level stays put up to 50 %, the wet one after it.
            float dry = std::min(1.0f, 2 - 2 * m), wet = std::min(1.0f, 2 * m) * 0.8f;
            out[0][i] = in[0][i] * dry + (mid + sd) * wet;
            out[1][i] = in[1][i] * dry + (mid - sd) * wet;
        }
    }
private:
    std::vector<float> line_[kL], pre_[2], ap_[2][4];
    size_t apPos_[2][4] = {{0}}, mask_ = 0, pmask_ = 0, w_ = 0;
    float len_[kL] = {0}, g_[kL], gh_[kL], gl_[kL], cg_[kL] = {0}, cgh_[kL] = {0}, cgl_[kL] = {0}, hi_[kL] = {0}, lo_[kL] = {0}, tap_[kL] = {0}, dtap_[kL] = {0}, kh_ = 0, kl_ = 0;
    double ph_[kL] = {0}, dph_[kL] = {0};
    Svf cut_[2][2];
    Ramp mix_, width_;
    Glide preT_, size_;
    int step_ = 0;
};

class Delay : public Builtin {
    enum P { Sync, Ms, Div, Fb, Mode, LoCut, HiCut, Mod, Mix };
public:
    Delay() : Builtin("delay", "Delay", "Space", false, {
        {ParamSpec::Switch, "sync", "Follow the tempo", "", "", 0, 1, 1, {}},
        {ParamSpec::Log, "time", "Delay time", "", "ms", 1, 4000, 350, {}},
        {ParamSpec::Choice, "division", "Note length", "", "", 0, 11, 6, {"1/32", "1/16 triplet", "1/16", "1/8 triplet", "1/16 dotted", "1/8", "1/8 dotted", "1/4 triplet", "1/4", "1/4 dotted", "1/2", "whole note"}},
        {ParamSpec::Linear, "feedback", "Feedback", "", "%", 0, 98, 35, {}},
        {ParamSpec::Choice, "mode", "Mode", "", "", 0, 2, 0, {"Stereo", "Ping pong", "Mono"}},
        {ParamSpec::Log, "lowcut", "Low cut", "Tone", "Hz", 20, 2000, 100, {}},
        {ParamSpec::Log, "highcut", "High cut", "Tone", "Hz", 500, 20000, 7000, {}},
        {ParamSpec::Linear, "wobble", "Tape wobble", "Tone", "%", 0, 100, 0, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 25, {}},
    }, {
        {"Dotted eighth", {}},
        {"Slapback", {{"sync", 0}, {"time", 110}, {"feedback", 5}, {"mix", 30}}},
        {"Ping pong quarters", {{"division", 8}, {"mode", 1}, {"feedback", 45}}},
        {"Old tape", {{"division", 5}, {"feedback", 50}, {"highcut", 3000}, {"lowcut", 200}, {"wobble", 40}}},
    }) {}
    double tailSeconds() const override { return 30; }
protected:
    void setup() override {
        size_t n = 1;
        while (n < (size_t)(sr_ * 8.2)) n <<= 1;
        for (auto& b : buf_) b.assign(n, 0.0f);
        mask_ = n - 1;
        fb_.setTime(sr_, 20); mix_.setTime(sr_, 20);
        fade_ = (int)(sr_ * 0.04);
        depth_.setTime(80, sr_);
    }
    void clear() override {
        for (auto& b : buf_) std::fill(b.begin(), b.end(), 0.0f);
        w_ = 0; cur_ = 0; x_ = 0; ph_ = 0;
        depth_.snap(val(Mod) / 100 * sr_ * 0.0015);
        for (auto& f : cut_) { f[0].clear(); f[1].clear(); }
        fb_.snap(val(Fb) / 100); mix_.snap(val(Mix) / 100);
    }
    void changed() override {
        fb_.set(val(Fb) / 100); mix_.set(val(Mix) / 100);
        for (auto& f : cut_) { f[0].set(Svf::HighPass, val(LoCut), 0.707, 0, sr_); f[1].set(Svf::LowPass, val(HiCut), 0.707, 0, sr_); }
    }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        static const double beats[12] = {0.125, 1 / 6.0, 0.25, 1 / 3.0, 0.375, 0.5, 0.75, 2 / 3.0, 1, 1.5, 2, 4};
        double want = val(Sync) > 0.5f ? beats[choice(Div)] * 60 / std::max(1.0, ti_ ? ti_->bpm : 120.0) * sr_ : val(Ms) * sr_ / 1000;
        want = clamp(want, 1.0, sr_ * 8);
        // A new time is faded to instead of swept to, so nothing changes pitch.
        if (cur_ == 0) cur_ = want;
        if (x_ == 0 && std::fabs(want - cur_) > 0.5) { next_ = want; x_ = fade_; }
        int mode = choice(Mode);
        depth_.target = val(Mod) / 100 * sr_ * 0.0015;
        double inc = 2 * kPi * 0.7 / sr_;
        for (int i = 0; i < n; ++i) {
            double wob = 0;
            depth_.step();
            double depth = depth_.cur;
            if (depth > 0) { ph_ += inc; if (ph_ > 2 * kPi) ph_ -= 2 * kPi; wob = depth * (1 + std::sin(ph_)); }
            float y[2];
            for (int c = 0; c < 2; ++c) {
                y[c] = tap(c, cur_ + wob);
                if (x_ > 0) { float k = (float)x_ / (float)fade_; y[c] = y[c] * k + tap(c, next_ + wob) * (1 - k); }
            }
            if (x_ > 0 && --x_ == 0) cur_ = next_;
            float fb = fb_.next(), m = mix_.next(), a = in[0][i], b = in[1][i], f0 = y[0], f1 = y[1];
            if (mode == 1) { a = 0.5f * (a + b); b = 0; f0 = y[1]; f1 = y[0]; }
            else if (mode == 2) { a = b = 0.5f * (a + b); f0 = f1 = 0.5f * (y[0] + y[1]); }
            float s0 = (float)cut_[0][1].run(cut_[0][0].run(f0)) * fb, s1 = (float)cut_[1][1].run(cut_[1][0].run(f1)) * fb;
            buf_[0][w_ & mask_] = a + s0;
            buf_[1][w_ & mask_] = b + s1;
            ++w_;
            float dry = std::min(1.0f, 2 - 2 * m), wet = std::min(1.0f, 2 * m);
            out[0][i] = in[0][i] * dry + y[0] * wet;
            out[1][i] = in[1][i] * dry + y[1] * wet;
        }
    }
private:
    inline float tap(int c, double d) const {
        d = std::max(d, 1.0);
        size_t k = (size_t)d;
        float f = (float)(d - (double)k);
        // w_ is the slot about to be written, so a delay of d ends at w_ - d.
        const float* b = buf_[c].data();
        float x0 = b[(w_ - k) & mask_], x1 = b[(w_ - k - 1) & mask_];
        return f == 0 ? x0 : x0 + (x1 - x0) * f;
    }
    std::vector<float> buf_[2];
    size_t mask_ = 0, w_ = 0;
    double cur_ = 0, next_ = 0, ph_ = 0;
    Glide depth_;
    int x_ = 0, fade_ = 1;
    Svf cut_[2][2];
    Ramp fb_, mix_;
};
}  // namespace
std::unique_ptr<Builtin> makeReverb() { return std::make_unique<Reverb>(); }
std::unique_ptr<Builtin> makeDelay() { return std::make_unique<Delay>(); }
}  // namespace mq
