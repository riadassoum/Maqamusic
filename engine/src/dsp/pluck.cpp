// Plucked strings: extended Karplus-Strong with exact tuning. The damping
// filter is symmetric, so it delays every partial by one whole sample, and the
// fractional part of the period is read with a six-point Lagrange polynomial;
// nothing else shifts the pitch.
#include <cstring>
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {
class Pluck : public Builtin {
    enum P { Strings, Detune, Bright, Decay, Pos, Hard, Rel, BodyMix, BodySize, Vib, VibHz, Spread, Vol, Upper, Skin, Click };
    static constexpr int kV = 24, kS = 3, kLen = 4096;
public:
    Pluck() : Builtin("pluck", "Plucked strings", "Instrument", true, {
        {ParamSpec::Choice, "strings", "Strings per note", "Strings", "", 0, 2, 1, {"One", "Two", "Three"}},
        {ParamSpec::Linear, "detune", "Detune between strings", "Strings", "cents", 0, 20, 2, {}},
        {ParamSpec::Linear, "brightness", "Brightness", "Strings", "%", 0, 100, 50, {}},
        {ParamSpec::Log, "decay", "Ring time", "Strings", "s", 0.1, 20, 3, {}},
        {ParamSpec::Linear, "position", "Plucking position", "Plectrum", "%", 2, 50, 15, {}},
        {ParamSpec::Linear, "hardness", "Plectrum hardness", "Plectrum", "%", 0, 100, 50, {}},
        {ParamSpec::Log, "release", "Damping time after release", "Strings", "ms", 10, 5000, 200, {}},
        {ParamSpec::Linear, "body", "Body resonance", "Body", "%", 0, 100, 50, {}},
        {ParamSpec::Linear, "bodySize", "Body size", "Body", "%", 50, 200, 100, {}},
        {ParamSpec::Linear, "vibrato", "Vibrato depth", "Movement", "cents", 0, 100, 0, {}},
        {ParamSpec::Linear, "vibratoRate", "Vibrato speed", "Movement", "Hz", 0.5, 12, 5.5, {}},
        {ParamSpec::Linear, "spread", "Stereo spread", "", "%", 0, 100, 25, {}},
        {ParamSpec::Linear, "volume", "Volume", "", "dB", -60, 12, 0, {}},
        {ParamSpec::Linear, "upper", "Ring of the upper register", "Strings", "%", 0, 100, 0, {}},
        {ParamSpec::Linear, "skin", "Skin bridge", "Body", "%", 0, 100, 0, {}},
        {ParamSpec::Linear, "click", "Plectrum click", "Plectrum", "%", 0, 100, 0, {}},
    }, {
        {"Oud", {{"strings", 1}, {"detune", 2.5}, {"brightness", 36}, {"decay", 3.2}, {"position", 13}, {"hardness", 45}, {"release", 260}, {"body", 80}, {"bodySize", 125}, {"volume", -3.1}}},
        {"Qanun", {{"strings", 2}, {"detune", 4}, {"brightness", 82}, {"decay", 5.5}, {"position", 6}, {"hardness", 95}, {"release", 1600}, {"body", 8}, {"bodySize", 60}, {"spread", 55}, {"upper", 85}, {"skin", 85}, {"click", 45}, {"volume", -7.7}}},
        {"Buzuq", {{"strings", 1}, {"detune", 3}, {"brightness", 80}, {"decay", 3}, {"position", 11}, {"hardness", 85}, {"release", 200}, {"body", 45}, {"bodySize", 85}, {"volume", -2.8}}},
        {"Saz", {{"strings", 2}, {"detune", 4}, {"brightness", 68}, {"decay", 2.8}, {"position", 10}, {"hardness", 65}, {"release", 200}, {"body", 50}, {"bodySize", 95}, {"volume", -3.4}}},
        {"Nylon guitar", {{"strings", 0}, {"brightness", 38}, {"decay", 3}, {"position", 20}, {"hardness", 30}, {"release", 180}, {"body", 65}, {"bodySize", 105}, {"volume", -1}}},
        {"Acoustic guitar", {{"strings", 0}, {"brightness", 72}, {"decay", 5}, {"position", 15}, {"hardness", 65}, {"release", 180}, {"body", 55}, {"volume", -2.6}}},
        {"Harp", {{"strings", 0}, {"brightness", 55}, {"decay", 6}, {"position", 40}, {"hardness", 25}, {"release", 2500}, {"body", 30}, {"bodySize", 140}, {"spread", 60}, {"volume", -3.6}}},
        {"Bass", {{"strings", 0}, {"brightness", 30}, {"decay", 5}, {"position", 18}, {"hardness", 25}, {"release", 120}, {"body", 30}, {"bodySize", 150}, {"spread", 0}, {"volume", -1}}},
    }) {}
    double tailSeconds() const override { return 20; }
protected:
    struct String { float d[kLen]; double cents = 0; float pan = 0; };
    struct Voice {
        bool used = false, on = false, held = false, choke = false;
        int32_t id = 0; int64_t age = 0;
        double key = 60, cents = 0, cur = 0, target = 0, t = 0;
        float level = 0, g = 1, fade = 1, damp = 0;
        int n = 1;
        size_t w = 0;
        double period = 100;
        float gain = 0.99f, s = 0.5f;
        float click = 0, c1 = 0, c2 = 0;
    };
    void setup() override {
        str_.resize((size_t)kV * kS);
        level_.setTime(sr_, 20);
        clickFall_ = (float)std::exp(-1 / (0.0025 * sr_));
        body();
    }
    void clear() override { for (auto& v : v_) v.used = false; for (auto& c : bf_) for (auto& f : c) f.clear(); for (auto& c : skin_) for (auto& f : c) f.clear(); wheel_ = 0; bend_ = 0; pedal_ = false; expr_ = 1; lfo_ = 0; left_ = 0; level_.snap((float)dbToGain(val(Vol))); bodyMix_.setTime(sr_, 20); bodyMix_.snap(val(BodyMix) / 100); skinMix_.setTime(sr_, 20); skinMix_.snap(val(Skin) / 100); }
    void changed() override { level_.set((float)dbToGain(val(Vol))); bodyMix_.set(val(BodyMix) / 100); skinMix_.set(val(Skin) / 100); body(); }
    void body() {
        static const double hz[5] = {105, 210, 390, 640, 1250}, q[5] = {7, 8, 5, 4, 2.5}, db[5] = {8, 9, 6, 4, 3};
        for (auto& c : bf_) for (int i = 0; i < 5; ++i) c[i].set(Svf::Bell, hz[i] * 100 / val(BodySize), q[i], db[i], sr_);
        for (auto& c : skin_) {
            c[0].set(Svf::HighPass, 190, 0.6, 0, sr_);
            c[1].set(Svf::Bell, 620, 2.2, 5, sr_);
            c[2].set(Svf::Bell, 1450, 1.8, 4, sr_);
            c[3].set(Svf::HighShelf, 3200, 0.7, 5, sr_);
        }
    }
    // The damping filter acts once a period, so left alone it takes the overtones
    // of a high note many times faster than those of a low one, as gut and a
    // wooden top do. Thin metal strings lose them at a rate that hardly depends
    // on the note: "upper" spreads the loss over the periods.
    double evenness(double f) const { return std::pow(std::min(1.0, 160 / f), val(Upper) / 100); }
    // Damping per turn so that the note loses 60 dB in the ring time.
    void tuneVoice(Voice& v) {
        double f = std::min(440 * std::exp2((v.cur - 6900) / 1200), sr_ / 12);
        v.period = sr_ / f;
        double t60 = val(Decay) * std::pow(clamp(220 / f, 0.1, 4.0), 0.5 - 0.3 * val(Upper) / 100);
        if (!v.on) t60 = std::min(t60, val(Rel) / 1000.0);
        double b = val(Bright) / 100, w = 2 * kPi / v.period;
        v.s = (float)clamp(((1 - b) * 0.75 + 0.02) * evenness(f) + (v.on ? 0 : 0.15), 0.0, 0.9);
        double h = 1 - v.s + v.s * std::cos(w);
        v.gain = (float)std::min(0.99999, std::pow(10.0, -3 * v.period / (sr_ * t60)) / h);
    }
    void note(const NoteEvent& e) override {
        if (e.type == NoteEvent::On) {
            Voice* b = nullptr;
            for (auto& v : v_) if (!v.used) { b = &v; break; }
            if (!b) { double s = 1e30; for (auto& v : v_) { double q = (v.on ? 1e3 : 0) + v.level + (double)v.age * 1e-9; if (q < s) { s = q; b = &v; } } }
            Voice& v = *b;
            v = Voice{};
            v.used = v.on = true;
            v.id = e.voiceId; v.age = ++clock_;
            v.key = e.key; v.cents = e.cents;
            v.cur = v.target = e.key * 100 + e.cents;
            v.n = choice(Strings) + 1;
            v.level = 1;
            tuneVoice(v);
            v.click = val(Click) / 100 * (0.15f + 0.85f * e.velocity * e.velocity) * 0.5f;
            for (int k = 0; k < v.n; ++k) excite(v, str_[(size_t)((b - v_) * kS + k)], k, e.velocity);
            return;
        }
        for (auto& v : v_) {
            if (!v.used || v.id != e.voiceId) continue;
            if (e.type == NoteEvent::Off && v.on) { if (pedal_) v.held = true; else { v.on = false; tuneVoice(v); } }
            else if (e.type == NoteEvent::Choke) v.choke = true;
            else if (e.type == NoteEvent::Tune) { v.key = e.key; v.cents = e.cents; v.target = e.key * 100 + e.cents; }
        }
    }
    // The string starts as the plectrum leaves it: a burst as long as one
    // period, softened by touch and velocity, notched by the plucking position.
    void excite(Voice& v, String& s, int k, float vel) {
        memset(s.d, 0, sizeof s.d);
        int p = std::min((int)std::ceil(v.period) + 1, kLen - 16);
        s.cents = v.n == 1 ? 0 : (k - (v.n - 1) * 0.5) * val(Detune) * 2 / v.n;
        // Three equal steps beat in one plain rhythm; a hand-tuned course does not.
        if (v.n == 3 && val(Skin) > 0) { static const double u[3] = {-0.62, 0.17, 0.45}; s.cents = u[k] * val(Detune); }
        s.pan = v.n == 1 ? 0.2f * rng_.bipolar() : (k - (v.n - 1) * 0.5f) * 0.8f;
        double hz = 500 * std::pow(20.0, 0.25 + 0.55 * val(Hard) / 100 * (0.4 + 0.6 * vel) + 0.2 * vel);
        OnePole a, c;
        a.setHz(hz, sr_); c.setHz(hz * 1.5, sr_);
        for (int i = 0; i < 32; ++i) c.lp(a.lp(rng_.bipolar()));
        float mean = 0;
        for (int i = 0; i < p; ++i) {
            // Half noise, half a sharp displacement, so soft notes keep a tone.
            float x = 0.65f * rng_.bipolar() + (i < p / 6 + 1 ? 1.2f : -0.2f);
            tmp_[i] = c.lp(a.lp(x));
            mean += tmp_[i];
        }
        mean /= (float)p;
        int d = std::max(1, (int)(val(Pos) / 100 * v.period));
        float amp = (0.1f + 0.9f * vel * vel) * 0.55f / std::sqrt((float)v.n) * (0.85f + 0.15f * rng_.unipolar()), e = 0;
        for (int i = 0; i < p; ++i) { float y = tmp_[i] - mean - 0.9f * (tmp_[(i - d % p + p) % p] - mean); s.d[i + 8] = y; e += y * y; }
        // Every note is equally strong whatever the filters took away.
        amp /= std::sqrt(e / (float)p) * 2.2f + 1e-6f;
        // The ear hears a short high note as weaker than a long low one.
        amp *= (float)clamp(std::pow(sr_ / v.period / 220, 0.25), 0.7, 1.6);
        for (int i = 0; i < p; ++i) s.d[i + 8] *= amp;
        v.w = (size_t)(p + 8);
    }
    void cc(int n, float x) override {
        if (n == 1) wheel_ = x;
        else if (n == 11 || n == 7) expr_ = x * x;
        else if (n == 64) { pedal_ = x >= 0.5f; if (!pedal_) for (auto& v : v_) if (v.used && v.held) { v.held = false; v.on = false; tuneVoice(v); } }
        else if (n == 129) bend_ = x * 200;
    }
    void render(const float* const*, const float* const*, float* const* out, int n) override {
        for (int at = 0; at < n;) {
            if (left_ == 0) {
                left_ = 32;
                lfo_ += 2 * kPi * val(VibHz) * 32 / sr_;
                if (lfo_ > 2 * kPi) lfo_ -= 2 * kPi;
            }
            int m = std::min(left_, n - at);
            double vib = (val(Vib) + wheel_ * 50) * std::sin(lfo_);
            for (int vi = 0; vi < kV; ++vi) {
                Voice& v = v_[vi];
                if (!v.used) continue;
                double want = v.target + bend_ + vib * std::min(1.0, v.t * 3);
                v.t += m / sr_;
                double from = v.cur;
                v.cur += (want - v.cur) * (1 - std::exp(-m / (0.006 * sr_)));
                if (std::fabs(want - v.cur) < 0.01) v.cur = want;
                if (v.cur != from) tuneVoice(v);
                float peak = 0, fade = v.fade, df = v.choke ? -fade / (float)m : 0;
                double p0 = sr_ / std::min(440 * std::exp2((from - 6900) / 1200), sr_ / 12);
                for (int k = 0; k < v.n; ++k) {
                    String& s = str_[(size_t)(vi * kS + k)];
                    double r = std::exp2(-s.cents / 1200), d = p0 * r - 1, dd = (v.period * r - 1 - d) / m;  // the filter gives one sample
                    float pan = s.pan * val(Spread) / 100, gl = std::sqrt(1 - pan), gr = std::sqrt(1 + pan), f = fade;
                    size_t w = v.w;
                    float h[8] = {0};
                    size_t id = 0;
                    for (int i = 0; i < m; ++i) {
                        d += dd;
                        if (i == 0 || dd != 0) {
                            id = (size_t)d;
                            double x = d - (double)id + 2;     // position inside the six points
                            double a0 = x, a1 = x - 1, a2 = x - 2, a3 = x - 3, a4 = x - 4, a5 = x - 5;
                            const double c[6] = {a1 * a2 * a3 * a4 * a5 / -120, a0 * a2 * a3 * a4 * a5 / 24, a0 * a1 * a3 * a4 * a5 / -12,
                                                 a0 * a1 * a2 * a4 * a5 / 12, a0 * a1 * a2 * a3 * a5 / -24, a0 * a1 * a2 * a3 * a4 / 120};
                            // Fraction and damping in one filter: y(n) = (1 - s) x(D) + s / 2 (x(D - 1) + x(D + 1)), D = d + 1.
                            for (int j = 0; j < 8; ++j)
                                h[j] = (float)((j > 0 && j < 7 ? (1 - v.s) * c[j - 1] : 0) + 0.5 * v.s * ((j < 6 ? c[j] : 0) + (j > 1 ? c[j - 2] : 0)));
                        }
                        float y = 0;
                        for (int j = 0; j < 8; ++j) y += h[j] * s.d[(w - id + 2 - (size_t)j) & (kLen - 1)];
                        float o = y * v.gain;
                        s.d[w & (kLen - 1)] = o;
                        ++w;
                        peak = std::max(peak, std::fabs(o));
                        f += df;
                        out[0][at + i] += o * gl * f;
                        out[1][at + i] += o * gr * f;
                    }
                    if (k == v.n - 1) v.w = w;
                }
                // The plectrum on the metal: a few milliseconds of high rustle.
                if (v.click > 1e-4f)
                    for (int i = 0; i < m; ++i) {
                        float x = rng_.bipolar() * v.click, y = x - v.c1;
                        v.c1 += 0.35f * y;
                        v.click *= clickFall_;
                        v.c2 += 0.6f * (y - v.c2);
                        out[0][at + i] += v.c2 * fade;
                        out[1][at + i] += v.c2 * fade;
                    }
                v.fade = fade + df * (float)m;
                v.level = std::max(peak, v.level * 0.98f);
                if (v.level < 1e-5f || v.choke) v.used = false;
            }
            at += m;
            left_ -= m;
        }
        for (int i = 0; i < n; ++i) {
            float g = level_.next() * expr_, b = bodyMix_.next(), k = skinMix_.next();
            for (int c = 0; c < 2; ++c) {
                double x = out[c][i], y = x;
                for (auto& f : bf_[c]) y = f.run(y);
                y = x + (0.7 * y - x) * b;
                if (k > 0) {
                    // Fish skin under the bridge: no deep body at all, a nasal
                    // patch in the middle and a light, open top.
                    double z = y;
                    for (auto& f : skin_[c]) z = f.run(z);
                    y += (z - y) * k;
                }
                out[c][i] = (float)y * g;
            }
        }
    }
private:
    Voice v_[kV];
    std::vector<String> str_;
    float tmp_[kLen];
    Svf bf_[2][5], skin_[2][4];
    float clickFall_ = 0.99f;
    Rng rng_;
    int64_t clock_ = 0;
    int left_ = 0;
    double lfo_ = 0, bend_ = 0;
    float wheel_ = 0, expr_ = 1;
    bool pedal_ = false;
    Ramp level_, bodyMix_, skinMix_;
};
}  // namespace
std::unique_ptr<Builtin> makePluck() { return std::make_unique<Pluck>(); }
}  // namespace mq
