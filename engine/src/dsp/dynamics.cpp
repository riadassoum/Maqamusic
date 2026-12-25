#include "core/loudness.h"
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {

inline float fastDb(float x) { return x > 1e-9f ? 8.6858896f * std::log(x) : -180.0f; }
inline float fastGain(float db) { return std::exp(db * 0.11512925f); }

// Feed-forward compressor working in decibels, with a soft knee and smooth
// decoupled attack and release (Giannoulis, Massberg and Reiss 2012).
class Compressor : public Builtin {
    enum P { Thr, Ratio, Att, Rel, Knee, Makeup, Auto, Mix, Detect, Side, ScHp };
public:
    Compressor() : Builtin("compressor", "Compressor", "Dynamics", false, {
        {ParamSpec::Linear, "threshold", "Threshold", "", "dB", -60, 0, -18, {}},
        {ParamSpec::Log, "ratio", "Ratio", "", "to 1", 1, 20, 3, {}},
        {ParamSpec::Log, "attack", "Attack", "", "ms", 0.1, 200, 10, {}},
        {ParamSpec::Log, "release", "Release", "", "ms", 10, 2000, 150, {}},
        {ParamSpec::Linear, "knee", "Knee", "", "dB", 0, 24, 6, {}},
        {ParamSpec::Linear, "makeup", "Makeup gain", "", "dB", -12, 30, 0, {}},
        {ParamSpec::Switch, "auto", "Automatic makeup", "", "", 0, 1, 0, {}},
        {ParamSpec::Linear, "mix", "Mix", "", "%", 0, 100, 100, {}},
        {ParamSpec::Choice, "detector", "Detector", "", "", 0, 1, 0, {"Peak", "Average"}},
        {ParamSpec::Switch, "sidechain", "Side chain", "Side chain", "", 0, 1, 0, {}},
        {ParamSpec::Log, "sideHz", "Side chain low cut", "Side chain", "Hz", 10, 500, 10, {}},
    }, {
        {"Gentle", {}},
        {"Vocal", {{"threshold", -22}, {"ratio", 3.5}, {"attack", 5}, {"release", 120}, {"makeup", 4}}},
        {"Oud and plucked strings", {{"threshold", -20}, {"ratio", 3}, {"attack", 25}, {"release", 200}, {"makeup", 3}}},
        {"Percussion punch", {{"threshold", -18}, {"ratio", 5}, {"attack", 30}, {"release", 80}, {"makeup", 4}}},
        {"Glue for the mix", {{"threshold", -14}, {"ratio", 2}, {"attack", 30}, {"release", 300}, {"knee", 12}, {"makeup", 1.5}, {"detector", 1}, {"sideHz", 90}}},
        {"Duck under the side chain", {{"threshold", -35}, {"ratio", 6}, {"attack", 10}, {"release", 350}, {"sidechain", 1}}},
    }) {}
    bool reducesGain() const override { return true; }
    double reductionDb() const override { return red_.load(std::memory_order_relaxed); }
protected:
    void setup() override { for (Ramp* r : {&thr_, &slope_, &knee_, &mk_, &mix_}) r->setTime(sr_, 20); }
    void clear() override { y1_ = yl_ = 0; ms_ = 0; hp_[0].z = hp_[1].z = 0; snap(); red_ = 0; }
    void targets(bool now) {
        float slope = 1 - 1 / val(Ratio), mk = val(Makeup) + (val(Auto) > 0.5f ? -val(Thr) * slope * 0.5f : 0);
        const std::pair<Ramp*, float> t[] = {{&thr_, val(Thr)}, {&slope_, slope}, {&knee_, val(Knee)}, {&mk_, mk}, {&mix_, val(Mix) / 100}};
        for (auto& p : t) now ? p.first->snap(p.second) : p.first->set(p.second);
        at_ = (float)std::exp(-1000 / (val(Att) * sr_));
        rt_ = (float)std::exp(-1000 / (val(Rel) * sr_));
        rms_ = (float)(1 - std::exp(-1 / (0.01 * sr_)));
        for (auto& h : hp_) h.setHz(val(ScHp), sr_);
    }
    void snap() { targets(true); }
    void changed() override { targets(false); }
    void render(const float* const* in, const float* const* side, float* const* out, int n) override {
        const float* const* key = val(Side) > 0.5f && side ? side : in;
        bool hp = val(ScHp) > 10.5f, avg = val(Detect) > 0.5f;
        float worst = 0;
        for (int i = 0; i < n; ++i) {
            float a = key[0][i], b = key[1][i];
            if (hp) { a = hp_[0].hp(a); b = hp_[1].hp(b); }
            float lv;
            if (avg) { ms_ += rms_ * (0.5f * (a * a + b * b) - ms_); lv = 0.5f * fastDb(ms_ * 2); }
            else lv = fastDb(std::max(std::fabs(a), std::fabs(b)));
            float t = thr_.next(), s = slope_.next(), w = knee_.next(), over = lv - t, gr;
            if (2 * over < -w) gr = 0;
            else if (2 * over <= w && w > 0) gr = s * (over + w / 2) * (over + w / 2) / (2 * w);
            else gr = s * over;
            y1_ = std::max(gr, rt_ * y1_ + (1 - rt_) * gr);
            yl_ = at_ * yl_ + (1 - at_) * y1_;
            worst = std::max(worst, yl_);
            float g = fastGain(mk_.next() - yl_), m = mix_.next();
            g = 1 + (g - 1) * m;
            out[0][i] = in[0][i] * g;
            out[1][i] = in[1][i] * g;
        }
        red_.store(worst, std::memory_order_relaxed);
    }
private:
    Ramp thr_, slope_, knee_, mk_, mix_;
    OnePole hp_[2];
    float at_ = 0, rt_ = 0, rms_ = 0, y1_ = 0, yl_ = 0, ms_ = 0;
    std::atomic<float> red_{0};
};

class Gate : public Builtin {
    enum P { Thr, Hyst, Range, Att, Hold, Rel, Side, ScHp };
public:
    Gate() : Builtin("gate", "Noise gate", "Dynamics", false, {
        {ParamSpec::Linear, "threshold", "Threshold", "", "dB", -80, 0, -45, {}},
        {ParamSpec::Linear, "hysteresis", "Hysteresis", "", "dB", 0, 20, 4, {}},
        {ParamSpec::Linear, "range", "Reduction", "", "dB", 0, 90, 60, {}},
        {ParamSpec::Log, "attack", "Attack", "", "ms", 0.1, 100, 1, {}},
        {ParamSpec::Log, "hold", "Hold", "", "ms", 1, 2000, 60, {}},
        {ParamSpec::Log, "release", "Release", "", "ms", 5, 3000, 150, {}},
        {ParamSpec::Switch, "sidechain", "Side chain", "Side chain", "", 0, 1, 0, {}},
        {ParamSpec::Log, "sideHz", "Side chain low cut", "Side chain", "Hz", 10, 500, 10, {}},
    }, {
        {"Standard", {}},
        {"Room noise behind a voice", {{"threshold", -42}, {"range", 18}, {"hold", 200}, {"release", 400}}},
        {"Tight percussion", {{"threshold", -30}, {"hold", 30}, {"release", 60}}},
    }) {}
    bool reducesGain() const override { return true; }
    double reductionDb() const override { return red_.load(std::memory_order_relaxed); }
protected:
    void clear() override { env_ = 0; g_ = 0; open_ = false; held_ = 0; }
    void render(const float* const* in, const float* const* side, float* const* out, int n) override {
        const float* const* key = val(Side) > 0.5f && side ? side : in;
        float on = (float)dbToGain(val(Thr)), off = (float)dbToGain(val(Thr) - val(Hyst)), fall = (float)std::exp(-1 / (0.008 * sr_));
        int hold = (int)(val(Hold) * sr_ / 1000);
        // The gain moves linearly in decibels: up over the attack, down over the release.
        float range = std::max(0.01f, val(Range)), up = range / (float)(val(Att) * sr_ / 1000), dn = range / (float)(val(Rel) * sr_ / 1000), worst = 0;
        bool hp = val(ScHp) > 10.5f;
        for (auto& h : hp_) h.setHz(val(ScHp), sr_);
        for (int i = 0; i < n; ++i) {
            float a = key[0][i], b = key[1][i];
            if (hp) { a = hp_[0].hp(a); b = hp_[1].hp(b); }
            env_ = std::max(std::max(std::fabs(a), std::fabs(b)), env_ * fall);
            if (env_ >= on) { open_ = true; held_ = hold; }
            else if (env_ < off && open_ && --held_ <= 0) open_ = false;
            g_ = open_ ? std::max(0.0f, g_ - up) : std::min(range, g_ + dn);
            worst = std::max(worst, g_);
            float g = g_ == 0 ? 1.0f : fastGain(-g_);
            out[0][i] = in[0][i] * g;
            out[1][i] = in[1][i] * g;
        }
        red_.store(worst, std::memory_order_relaxed);
    }
private:
    OnePole hp_[2];
    float env_ = 0, g_ = 0;               // g_: present reduction in dB
    bool open_ = false;
    int held_ = 0;
    std::atomic<float> red_{0};
};

// Look-ahead limiter on true peaks: the gain that every coming peak needs is
// held over the look-ahead by a sliding minimum and then averaged over the same
// length, so it arrives in time and without a corner.
class Limiter : public Builtin {
    enum P { Gain, Ceil, Rel };
public:
    Limiter() : Builtin("limiter", "True peak limiter", "Dynamics", false, {
        {ParamSpec::Linear, "gain", "Input gain", "", "dB", -12, 30, 0, {}},
        {ParamSpec::Linear, "ceiling", "Ceiling", "", "dB", -12, 0, -1, {}},
        {ParamSpec::Log, "release", "Release", "", "ms", 10, 1000, 120, {}},
    }, {
        {"Safety only", {}},
        {"Louder", {{"gain", 4}}},
        {"Much louder", {{"gain", 8}, {"release", 80}}},
    }) {}
    int latency() const override { return look_ + TruePeak::kTaps / 2; }
    bool reducesGain() const override { return true; }
    double reductionDb() const override { return red_.load(std::memory_order_relaxed); }
protected:
    void setup() override {
        look_ = std::max(16, (int)(sr_ * 0.003));
        size_t d = 1;
        while (d < (size_t)look_ * 2 + 64) d <<= 1;
        for (auto& b : dl_) b.assign(d, 0.0f);
        need_.assign(d, 1.0f);
        box_.assign((size_t)look_, 1.0f);
        minq_.assign(d, 0);
        mask_ = d - 1;
        in_.setTime(sr_, 20);
        ceil_.setTime(sr_, 20);
    }
    void clear() override {
        for (auto& b : dl_) std::fill(b.begin(), b.end(), 0.0f);
        std::fill(need_.begin(), need_.end(), 1.0f);
        std::fill(box_.begin(), box_.end(), 1.0f);
        sum_ = look_; bp_ = 0; w_ = 0; qh_ = qt_ = 0; env_ = 1;
        for (auto& t : tp_) t.reset();
        in_.snap((float)dbToGain(val(Gain)));
        ceil_.snap((float)dbToGain(val(Ceil) - 0.05));
        red_ = 0;
    }
    void changed() override {
        in_.set((float)dbToGain(val(Gain)));
        ceil_.set((float)dbToGain(val(Ceil) - 0.05));   // room for what a moving gain adds between samples
        rel_ = (float)(1 - std::exp(-1000 / (val(Rel) * sr_)));
    }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        float low = 1;
        const int half = TruePeak::kTaps / 2;
        for (int i = 0; i < n; ++i) {
            float g = in_.next(), a = in[0][i] * g, b = in[1][i] * g, c = ceil_.next();
            dl_[0][w_ & mask_] = a; dl_[1][w_ & mask_] = b;
            float pk = std::max(tp_[0].push(a), tp_[1].push(b));
            float nd = pk > c ? c / pk : 1.0f;
            need_[w_ & mask_] = nd;
            // Monotone queue: its head is the smallest gain of the last look_ + 1 samples.
            while (qt_ > qh_ && need_[minq_[(qt_ - 1) & mask_] & mask_] >= nd) --qt_;
            minq_[qt_++ & mask_] = w_;
            while (minq_[qh_ & mask_] + (size_t)look_ < w_) ++qh_;
            float m = need_[minq_[qh_ & mask_] & mask_];
            env_ = m < env_ ? m : env_ + (m - env_) * rel_;
            sum_ += (double)env_ - box_[(size_t)bp_];
            box_[(size_t)bp_] = env_;
            if (++bp_ == look_) {
                bp_ = 0;
                sum_ = 0;                                 // rounding errors must not add up
                for (float v : box_) sum_ += v;
            }
            float gr = std::min(1.0f, (float)(sum_ / look_));
            low = std::min(low, gr);
            size_t r = w_ - (size_t)(look_ + half);
            out[0][i] = dl_[0][r & mask_] * gr;
            out[1][i] = dl_[1][r & mask_] * gr;
            ++w_;
        }
        red_.store((float)-gainToDb(low), std::memory_order_relaxed);
    }
private:
    int look_ = 144, bp_ = 0;
    std::vector<float> dl_[2], need_, box_;
    std::vector<size_t> minq_;
    size_t mask_ = 0, w_ = 0, qh_ = 0, qt_ = 0;
    double sum_ = 0;
    float env_ = 1, rel_ = 0.001f;
    TruePeak tp_[2];
    Ramp in_, ceil_;
    std::atomic<float> red_{0};
};
}  // namespace
std::unique_ptr<Builtin> makeCompressor() { return std::make_unique<Compressor>(); }
std::unique_ptr<Builtin> makeGate() { return std::make_unique<Gate>(); }
std::unique_ptr<Builtin> makeLimiter() { return std::make_unique<Limiter>(); }
}  // namespace mq
