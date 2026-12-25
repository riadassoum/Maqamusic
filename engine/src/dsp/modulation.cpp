// Chorus, flanger and phaser.
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {
// A delay line read with cubic interpolation.
struct ModDelay {
    std::vector<float> b; size_t mask = 0, w = 0;
    void prepare(size_t n) { size_t k = 1; while (k < n + 8) k <<= 1; b.assign(k, 0.0f); mask = k - 1; w = 0; }
    void clear() { std::fill(b.begin(), b.end(), 0.0f); }
    inline void push(float x) { b[w++ & mask] = x; }
    inline float read(double d) const {              // d >= 1: samples before the newest one
        size_t i = (size_t)d; float f = (float)(d - (double)i);
        float a = b[(w - i) & mask], c0 = b[(w - i - 1) & mask], c1 = b[(w - i - 2) & mask], c2 = b[(w - i - 3) & mask];
        float m = 0.5f * (c1 - a), q = a - 2.5f * c0 + 2 * c1 - 0.5f * c2, r = 0.5f * (c2 - a) + 1.5f * (c0 - c1);
        return ((r * f + q) * f + m) * f + c0;
    }
};

class Chorus : public Builtin {
    enum P { Voices, Rate, Depth, Dly, Width, Mix };
public:
    Chorus() : Builtin("chorus", "Chorus", "Modulation", false, {
        {ParamSpec::Choice, "voices", "Voices", "", "", 0, 3, 1, {"One", "Two", "Three", "Four"}},
        {ParamSpec::Log, "rate", "Speed", "", "Hz", 0.05, 10, 0.6, {}},
        {ParamSpec::Linear, "depth", "Depth", "", "ms", 0, 8, 2.5, {}},
        {ParamSpec::Linear, "delay", "Delay", "", "ms", 2, 40, 12, {}},
        {ParamSpec::Linear, "width", "Width", "", "%", 0, 100, 80, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 40, {}},
    }, {{"Soft", {}}, {"Wide ensemble", {{"voices", 3}, {"rate", 0.35}, {"depth", 3.5}, {"width", 100}, {"mix", 50}}}, {"Fast shimmer", {{"rate", 4}, {"depth", 0.6}, {"mix", 35}}}}) {}
    double tailSeconds() const override { return 0.1; }
protected:
    void setup() override { for (auto& d : d_) d.prepare((size_t)(sr_ * 0.06)); for (auto& g : g_) g.setTime(60, sr_); mix_.setTime(sr_, 20); for (auto& r : lv_) r.setTime(sr_, 30); }
    void clear() override { for (auto& d : d_) d.clear(); ph_ = 0; snap(); }
    void snap() { goals(); g_[0].snap(g_[0].target); g_[1].snap(g_[1].target); g_[2].snap(g_[2].target); mix_.snap(val(Mix) / 100); for (int i = 0; i < 4; ++i) lv_[i].snap(i <= choice(Voices) ? 1.0f : 0.0f); }
    void goals() { g_[0].target = val(Depth) * sr_ / 2000; g_[1].target = val(Dly) * sr_ / 1000; g_[2].target = val(Width) / 100; }
    void changed() override { goals(); mix_.set(val(Mix) / 100); for (int i = 0; i < 4; ++i) lv_[i].set(i <= choice(Voices) ? 1.0f : 0.0f); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        double inc = 2 * kPi * val(Rate) / sr_;
        for (int i = 0; i < n; ++i) {
            for (auto& g : g_) g.step();
            ph_ += inc; if (ph_ > 2 * kPi) ph_ -= 2 * kPi;
            d_[0].push(in[0][i]); d_[1].push(in[1][i]);
            float l = 0, r = 0, sum = 0;
            for (int k = 0; k < 4; ++k) {
                float v = lv_[k].next();
                if (v <= 0) continue;
                double p = ph_ + k * kPi / 2, base = g_[1].cur * (1 + 0.13 * k), dp = std::min(g_[0].cur, base - 2);
                l += v * d_[0].read(base + dp * std::sin(p));
                r += v * d_[1].read(base + dp * std::sin(p + kPi / 2 * g_[2].cur));
                sum += v;
            }
            float m = mix_.next(), nrm = sum > 0 ? 1 / std::sqrt(std::max(1.0f, sum)) : 0;
            out[0][i] = in[0][i] * (1 - m * 0.5f) + l * nrm * m;
            out[1][i] = in[1][i] * (1 - m * 0.5f) + r * nrm * m;
        }
    }
private:
    ModDelay d_[2]; Glide g_[3]; Ramp mix_, lv_[4]; double ph_ = 0;
};

class Flanger : public Builtin {
    enum P { Rate, Depth, Dly, Fb, Width, Mix };
public:
    Flanger() : Builtin("flanger", "Flanger", "Modulation", false, {
        {ParamSpec::Log, "rate", "Speed", "", "Hz", 0.02, 10, 0.25, {}},
        {ParamSpec::Linear, "depth", "Depth", "", "ms", 0, 6, 2, {}},
        {ParamSpec::Linear, "delay", "Delay", "", "ms", 0.3, 10, 1, {}},
        {ParamSpec::Linear, "feedback", "Feedback", "", "%", -95, 95, 50, {}},
        {ParamSpec::Linear, "width", "Width", "", "%", 0, 100, 50, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 50, {}},
    }, {{"Classic", {}}, {"Deep jet", {{"rate", 0.1}, {"depth", 5}, {"feedback", 80}}}, {"Hollow", {{"feedback", -70}, {"rate", 0.4}}}}) {}
    double tailSeconds() const override { return 1; }
protected:
    void setup() override { for (auto& d : d_) d.prepare((size_t)(sr_ * 0.02)); for (auto& g : g_) g.setTime(60, sr_); mix_.setTime(sr_, 20); fb_.setTime(sr_, 20); }
    void goals() { g_[0].target = val(Depth) * sr_ / 1000; g_[1].target = std::max(3.0, val(Dly) * sr_ / 1000); g_[2].target = val(Width) / 100; }
    void clear() override { for (auto& d : d_) d.clear(); ph_ = 0; y_[0] = y_[1] = 0; goals(); for (auto& g : g_) g.snap(g.target); mix_.snap(val(Mix) / 100); fb_.snap(val(Fb) / 100); }
    void changed() override { goals(); mix_.set(val(Mix) / 100); fb_.set(val(Fb) / 100); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        double inc = 2 * kPi * val(Rate) / sr_;
        for (int i = 0; i < n; ++i) {
            for (auto& g : g_) g.step();
            ph_ += inc; if (ph_ > 2 * kPi) ph_ -= 2 * kPi;
            float fb = fb_.next(), m = mix_.next();
            for (int c = 0; c < 2; ++c) {
                d_[c].push(in[c][i] + y_[c] * fb);
                y_[c] = d_[c].read(g_[1].cur + g_[0].cur * 0.5 * (1 + std::sin(ph_ + c * kPi / 2 * g_[2].cur)));
                out[c][i] = in[c][i] * (1 - 0.5f * m) + y_[c] * m;
            }
        }
    }
private:
    ModDelay d_[2]; Glide g_[3]; Ramp mix_, fb_; double ph_ = 0; float y_[2] = {0, 0};
};

class Phaser : public Builtin {
    enum P { Stages, Rate, Center, Depth, Fb, Width, Mix };
public:
    Phaser() : Builtin("phaser", "Phaser", "Modulation", false, {
        {ParamSpec::Choice, "stages", "Stages", "", "", 0, 3, 1, {"4", "6", "8", "12"}},
        {ParamSpec::Log, "rate", "Speed", "", "Hz", 0.02, 10, 0.4, {}},
        {ParamSpec::Log, "center", "Centre frequency", "", "Hz", 100, 6000, 900, {}},
        {ParamSpec::Linear, "depth", "Depth", "", "octaves", 0, 3, 1.5, {}},
        {ParamSpec::Linear, "feedback", "Feedback", "", "%", 0, 90, 35, {}},
        {ParamSpec::Linear, "width", "Width", "", "%", 0, 100, 40, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 50, {}},
    }, {{"Slow sweep", {}}, {"Vibrant", {{"rate", 2.5}, {"depth", 0.8}, {"stages", 0}}}, {"Deep space", {{"rate", 0.08}, {"depth", 2.8}, {"feedback", 70}, {"stages", 3}}}}) {}
    double tailSeconds() const override { return 1; }
protected:
    void setup() override { for (auto& g : g_) g.setTime(60, sr_); mix_.setTime(sr_, 20); fb_.setTime(sr_, 20); xf_.setTime(sr_, 20); }
    void goals() { g_[0].target = std::log2(val(Center)); g_[1].target = val(Depth); g_[2].target = val(Width) / 100; }
    void clear() override { for (auto& c : z_) for (auto& s : c) s = 0; y_[0] = y_[1] = 0; ph_ = 0; goals(); for (auto& g : g_) g.snap(g.target); mix_.snap(val(Mix) / 100); fb_.snap(val(Fb) / 100); xf_.snap(1); st_ = old_ = stages(); }
    int stages() const { static const int s[4] = {4, 6, 8, 12}; return s[choice(Stages)]; }
    void changed() override { goals(); mix_.set(val(Mix) / 100); fb_.set(val(Fb) / 100); if (stages() != st_) { old_ = st_; st_ = stages(); xf_.snap(0); xf_.set(1); } }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        double inc = 2 * kPi * val(Rate) / sr_;
        for (int i = 0; i < n; ++i) {
            for (auto& g : g_) g.step();
            ph_ += inc; if (ph_ > 2 * kPi) ph_ -= 2 * kPi;
            float fb = fb_.next(), m = mix_.next(), xf = xf_.next();
            for (int c = 0; c < 2; ++c) {
                double hz = std::exp2(g_[0].cur + g_[1].cur * std::sin(ph_ + c * kPi / 2 * g_[2].cur));
                float t = (float)std::tan(kPi * clamp(hz, 20.0, sr_ * 0.45) / sr_), a = (t - 1) / (t + 1);
                float x = in[c][i] + y_[c] * fb, was = 0, is = 0;
                for (int k = 0; k < 12; ++k) {
                    float y = a * x + z_[c][k];
                    z_[c][k] = x - a * y;
                    x = y;
                    if (k + 1 == old_) was = y;
                    if (k + 1 == st_) is = y;
                }
                y_[c] = was + (is - was) * xf;
                out[c][i] = in[c][i] * (1 - 0.5f * m) + y_[c] * m;
            }
        }
    }
private:
    Glide g_[3]; Ramp mix_, fb_, xf_; double ph_ = 0; float z_[2][12] = {{0}}, y_[2] = {0, 0}; int st_ = 6, old_ = 6;
};
}  // namespace
std::unique_ptr<Builtin> makeChorus() { return std::make_unique<Chorus>(); }
std::unique_ptr<Builtin> makeFlanger() { return std::make_unique<Flanger>(); }
std::unique_ptr<Builtin> makePhaser() { return std::make_unique<Phaser>(); }
}  // namespace mq
