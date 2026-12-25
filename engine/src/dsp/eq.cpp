#include "filters.h"
#include "registry.h"
namespace mq {
namespace {
// Seven bands: low cut, low shelf, three bells, high shelf, high cut.
class Eq : public Builtin {
    enum P { LcOn, LcHz, LcSlope, LsHz, LsDb, B1Hz, B1Db, B1Q, B2Hz, B2Db, B2Q, B3Hz, B3Db, B3Q, HsHz, HsDb, HcOn, HcHz, HcSlope, Out };
    static constexpr int kStep = 16;
public:
    Eq() : Builtin("eq", "Equalizer", "EQ", false, {
        {ParamSpec::Switch, "lowcutOn", "Low cut", "Low cut", "", 0, 1, 0, {}},
        {ParamSpec::Log, "lowcutHz", "Low cut frequency", "Low cut", "Hz", 16, 1000, 60, {}},
        {ParamSpec::Choice, "lowcutSlope", "Low cut slope", "Low cut", "", 0, 1, 0, {"12 dB per octave", "24 dB per octave"}},
        {ParamSpec::Log, "lowHz", "Low shelf frequency", "Low shelf", "Hz", 30, 1000, 120, {}},
        {ParamSpec::Linear, "lowDb", "Low shelf gain", "Low shelf", "dB", -24, 24, 0, {}},
        {ParamSpec::Log, "band1Hz", "Low mid frequency", "Low mid", "Hz", 40, 16000, 350, {}},
        {ParamSpec::Linear, "band1Db", "Low mid gain", "Low mid", "dB", -24, 24, 0, {}},
        {ParamSpec::Log, "band1Q", "Low mid width Q", "Low mid", "", 0.2, 20, 1, {}},
        {ParamSpec::Log, "band2Hz", "Mid frequency", "Mid", "Hz", 40, 16000, 1200, {}},
        {ParamSpec::Linear, "band2Db", "Mid gain", "Mid", "dB", -24, 24, 0, {}},
        {ParamSpec::Log, "band2Q", "Mid width Q", "Mid", "", 0.2, 20, 1, {}},
        {ParamSpec::Log, "band3Hz", "High mid frequency", "High mid", "Hz", 40, 16000, 3500, {}},
        {ParamSpec::Linear, "band3Db", "High mid gain", "High mid", "dB", -24, 24, 0, {}},
        {ParamSpec::Log, "band3Q", "High mid width Q", "High mid", "", 0.2, 20, 1, {}},
        {ParamSpec::Log, "highHz", "High shelf frequency", "High shelf", "Hz", 1000, 18000, 8000, {}},
        {ParamSpec::Linear, "highDb", "High shelf gain", "High shelf", "dB", -24, 24, 0, {}},
        {ParamSpec::Switch, "highcutOn", "High cut", "High cut", "", 0, 1, 0, {}},
        {ParamSpec::Log, "highcutHz", "High cut frequency", "High cut", "Hz", 500, 20000, 16000, {}},
        {ParamSpec::Choice, "highcutSlope", "High cut slope", "High cut", "", 0, 1, 0, {"12 dB per octave", "24 dB per octave"}},
        {ParamSpec::Linear, "output", "Output gain", "", "dB", -24, 24, 0, {}},
    }, {
        {"Flat", {}},
        {"Remove rumble", {{"lowcutOn", 1}, {"lowcutHz", 80}, {"lowcutSlope", 1}}},
        {"Vocal clarity", {{"lowcutOn", 1}, {"lowcutHz", 90}, {"band1Hz", 300}, {"band1Db", -3}, {"band3Hz", 3500}, {"band3Db", 3}, {"highDb", 2}, {"highHz", 10000}}},
        {"Warm oud", {{"lowcutOn", 1}, {"lowcutHz", 50}, {"lowHz", 160}, {"lowDb", 3}, {"band2Hz", 900}, {"band2Db", -2}, {"band3Hz", 3000}, {"band3Db", 1.5}}},
        {"Bright qanun", {{"lowcutOn", 1}, {"lowcutHz", 100}, {"band1Hz", 400}, {"band1Db", -2}, {"highHz", 6000}, {"highDb", 4}}},
        {"Telephone", {{"lowcutOn", 1}, {"lowcutHz", 350}, {"lowcutSlope", 1}, {"highcutOn", 1}, {"highcutHz", 3400}, {"highcutSlope", 1}, {"band2Hz", 1500}, {"band2Db", 6}}},
    }) {}
protected:
    void setup() override {
        for (int i = 0; i < Out + 1; ++i) { p_[i].setTime(20, sr_ / kStep); p_[i].snap(target(i)); }
        fresh_ = true;
    }
    void clear() override { for (auto& c : f_) for (auto& b : c) b.clear(); left_ = 0; }
    double target(int i) const {
        double v = val(i);
        bool hz = i == LcHz || i == LsHz || i == B1Hz || i == B2Hz || i == B3Hz || i == HsHz || i == HcHz;
        return hz ? std::log2(v) : v;
    }
    void changed() override { for (int i = 0; i <= Out; ++i) p_[i].target = target(i); }
    void render(const float* const* in, const float* const*, float* const* out, int n) override {
        for (int i = 0; i < n;) {
            if (left_ == 0) { update(); left_ = kStep; }
            int m = std::min(left_, n - i);
            for (int c = 0; c < 2; ++c)
                for (int k = i; k < i + m; ++k) {
                    double x = in[c][k];
                    if (lcOn_ > 0) { double y = f_[c][0].run(x); if (lc4_) y = f_[c][1].run(y); x += (y - x) * lcOn_; }
                    for (int b = 2; b < 7; ++b) if (use_[b]) x = f_[c][b].run(x);
                    if (hcOn_ > 0) { double y = f_[c][7].run(x); if (hc4_) y = f_[c][8].run(y); x += (y - x) * hcOn_; }
                    out[c][k] = (float)(x * gain_);
                }
            i += m;
            left_ -= m;
        }
    }
private:
    void update() {
        bool moved = fresh_;
        for (auto& p : p_) moved |= p.step();
        if (!moved) return;
        fresh_ = false;
        lcOn_ = p_[LcOn].cur; hcOn_ = p_[HcOn].cur;
        lc4_ = p_[LcSlope].target > 0.5; hc4_ = p_[HcSlope].target > 0.5;
        gain_ = std::pow(10.0, p_[Out].cur / 20);
        auto hz = [&](int i) { return std::exp2(p_[i].cur); };
        auto& f = f_[0];
        f[0].set(Svf::HighPass, hz(LcHz), lc4_ ? 0.5411961 : 0.7071068, 0, sr_);
        f[1].set(Svf::HighPass, hz(LcHz), 1.3065630, 0, sr_);
        f[2].set(Svf::LowShelf, hz(LsHz), 0.7071068, p_[LsDb].cur, sr_);
        for (int b = 0; b < 3; ++b) f[3 + b].set(Svf::Bell, hz(B1Hz + 3 * b), p_[B1Q + 3 * b].cur, p_[B1Db + 3 * b].cur, sr_);
        f[6].set(Svf::HighShelf, hz(HsHz), 0.7071068, p_[HsDb].cur, sr_);
        f[7].set(Svf::LowPass, hz(HcHz), hc4_ ? 0.5411961 : 0.7071068, 0, sr_);
        f[8].set(Svf::LowPass, hz(HcHz), 1.3065630, 0, sr_);
        const int db[5] = {LsDb, B1Db, B2Db, B3Db, HsDb};
        for (int b = 0; b < 5; ++b) {
            use_[b + 2] = p_[db[b]].cur != 0 || p_[db[b]].target != 0;
            if (!use_[b + 2]) { f_[0][b + 2].clear(); f_[1][b + 2].clear(); }
        }
        for (int b = 0; b < 9; ++b) f_[1][b].copy(f_[0][b]);
    }
    Glide p_[Out + 1];
    Svf f_[2][9];
    bool use_[9] = {false}, lc4_ = false, hc4_ = false, fresh_ = true;
    double lcOn_ = 0, hcOn_ = 0, gain_ = 1;
    int left_ = 0;
};
}  // namespace
std::unique_ptr<Builtin> makeEq() { return std::make_unique<Eq>(); }
}  // namespace mq
