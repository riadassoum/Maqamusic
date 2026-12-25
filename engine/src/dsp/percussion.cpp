// Percussion made from decaying modes, a noise burst and jingles.
#include <cstring>
#include "filters.h"
#include "registry.h"
namespace mq {
namespace {
struct Hit {
    float hz, drop, decay;            // lowest mode, pitch fall in semitones, seconds
    float modes;                      // level of the upper modes of a round skin
    float tone;                       // level of all modes
    float noise, noiseHz, noiseDecay, noiseQ;
    float jingle, jingleDecay;
    int group;                        // the same group cuts itself off (open and closed hat)
};
struct Key { int key; Hit h; };
struct Kit { const char* name; std::vector<Key> keys; };

// 36 dum, 40 tak, 38 soft tak (ka), 42 sak or hat, 54 tambourine are the keys the
// rhythms of the add-on use; General MIDI around them.
const std::vector<Kit>& kits() {
    static const std::vector<Kit> k = {
        {"Darbuka", {
            {36, {92, 3.5f, 0.42f, 0.25f, 1.0f, 0.10f, 700, 0.03f, 0.8f, 0, 0, 0}},
            {38, {410, 0.5f, 0.05f, 0.9f, 0.45f, 0.25f, 3000, 0.035f, 1.0f, 0, 0, 0}},
            {40, {455, 0.4f, 0.09f, 1.2f, 0.8f, 0.40f, 4200, 0.045f, 1.2f, 0, 0, 0}},
            {39, {300, 0.4f, 0.03f, 0.6f, 0.35f, 0.6f, 1500, 0.05f, 0.8f, 0, 0, 0}},
            {42, {520, 0.2f, 0.025f, 0.9f, 0.4f, 0.5f, 5200, 0.03f, 1.5f, 0, 0, 0}},
            {46, {455, 0.3f, 0.16f, 1.2f, 0.8f, 0.2f, 4000, 0.06f, 1.2f, 0, 0, 0}},
            {54, {430, 0, 0.03f, 0.5f, 0.15f, 0.1f, 6000, 0.03f, 1, 0.55f, 0.22f, 0}}}},
        {"Riqq", {
            {36, {128, 2, 0.24f, 0.3f, 0.9f, 0.06f, 900, 0.03f, 0.8f, 0.10f, 0.18f, 0}},
            {38, {520, 0.3f, 0.04f, 0.9f, 0.35f, 0.2f, 3500, 0.03f, 1, 0.22f, 0.14f, 0}},
            {40, {610, 0.3f, 0.07f, 1.2f, 0.65f, 0.35f, 4800, 0.04f, 1.2f, 0.32f, 0.2f, 0}},
            {39, {350, 0.3f, 0.03f, 0.6f, 0.3f, 0.5f, 1700, 0.04f, 0.8f, 0.05f, 0.08f, 0}},
            {42, {700, 0, 0.02f, 0.5f, 0.08f, 0.1f, 6000, 0.02f, 1, 0.50f, 0.07f, 1}},
            {46, {700, 0, 0.02f, 0.5f, 0.05f, 0.05f, 6000, 0.02f, 1, 0.60f, 0.45f, 1}},
            {54, {700, 0, 0.02f, 0.5f, 0.05f, 0.05f, 6000, 0.02f, 1, 0.70f, 0.28f, 0}}}},
        {"Daff", {
            {36, {68, 2.5f, 0.55f, 0.35f, 1.0f, 0.08f, 500, 0.05f, 0.7f, 0.06f, 0.3f, 0}},
            {38, {260, 0.4f, 0.07f, 1, 0.45f, 0.25f, 2200, 0.05f, 0.9f, 0.08f, 0.2f, 0}},
            {40, {290, 0.4f, 0.13f, 1.2f, 0.75f, 0.35f, 3000, 0.06f, 1, 0.12f, 0.3f, 0}},
            {39, {190, 0.4f, 0.05f, 0.7f, 0.4f, 0.6f, 1200, 0.06f, 0.8f, 0.05f, 0.1f, 0}},
            {42, {300, 0, 0.04f, 0.7f, 0.2f, 0.2f, 4000, 0.03f, 1, 0.3f, 0.12f, 0}},
            {54, {300, 0, 0.03f, 0.5f, 0.05f, 0.05f, 6000, 0.02f, 1, 0.55f, 0.4f, 0}}}},
        {"Drum kit", {
            {35, {48, 12, 0.35f, 0.05f, 1.1f, 0.08f, 2500, 0.012f, 0.7f, 0, 0, 0}},
            {36, {54, 14, 0.30f, 0.05f, 1.1f, 0.14f, 3200, 0.012f, 0.7f, 0, 0, 0}},
            {37, {820, 0.2f, 0.03f, 1, 0.5f, 0.35f, 3000, 0.02f, 1.5f, 0, 0, 0}},
            {38, {186, 3, 0.12f, 0.8f, 0.55f, 0.75f, 3800, 0.16f, 0.5f, 0, 0, 0}},
            {39, {900, 0, 0.01f, 0.2f, 0.05f, 1.1f, 1500, 0.11f, 1.6f, 0, 0, 0}},
            {40, {210, 3, 0.10f, 0.9f, 0.6f, 0.65f, 4500, 0.13f, 0.5f, 0, 0, 0}},
            {41, {82, 4, 0.45f, 0.3f, 0.95f, 0.08f, 1200, 0.03f, 0.8f, 0, 0, 0}},
            {42, {0, 0, 0, 0, 0, 0.35f, 9500, 0.035f, 0.7f, 0.25f, 0.04f, 1}},
            {43, {98, 4, 0.40f, 0.3f, 0.95f, 0.08f, 1300, 0.03f, 0.8f, 0, 0, 0}},
            {44, {0, 0, 0, 0, 0, 0.25f, 8000, 0.05f, 0.7f, 0.2f, 0.05f, 1}},
            {45, {118, 4, 0.36f, 0.3f, 0.95f, 0.08f, 1500, 0.03f, 0.8f, 0, 0, 0}},
            {46, {0, 0, 0, 0, 0, 0.35f, 9000, 0.32f, 0.6f, 0.3f, 0.35f, 1}},
            {47, {142, 4, 0.33f, 0.3f, 0.95f, 0.08f, 1700, 0.03f, 0.8f, 0, 0, 0}},
            {48, {170, 4, 0.30f, 0.3f, 0.95f, 0.08f, 1900, 0.03f, 0.8f, 0, 0, 0}},
            {49, {0, 0, 0, 0, 0, 0.6f, 7000, 1.1f, 0.4f, 0.4f, 1.2f, 0}},
            {50, {200, 4, 0.27f, 0.3f, 0.95f, 0.08f, 2100, 0.03f, 0.8f, 0, 0, 0}},
            {51, {0, 0, 0, 0, 0, 0.12f, 6500, 0.5f, 0.8f, 0.5f, 0.9f, 0}},
            {54, {0, 0, 0, 0, 0, 0.1f, 8000, 0.03f, 1, 0.6f, 0.2f, 0}},
            {56, {560, 0, 0.18f, 0.9f, 0.6f, 0.05f, 3000, 0.01f, 1, 0, 0, 0}},
            {57, {0, 0, 0, 0, 0, 0.6f, 6000, 1.3f, 0.4f, 0.4f, 1.4f, 0}}}},
    };
    return k;
}

class Percussion : public Builtin {
    enum P { KitP, Tune, Decay, Noise, Jingle, Bright, Spread, Vol };
    static constexpr int kV = 32, kM = 6, kJ = 5;
public:
    Percussion() : Builtin("percussion", "Percussion", "Instrument", true, {
        {ParamSpec::Choice, "kit", "Drum", "", "", 0, 3, 0, {"Darbuka", "Riqq", "Daff", "Drum kit"}},
        {ParamSpec::Linear, "tune", "Tuning", "", "semitones", -12, 12, 0, {}},
        {ParamSpec::Log, "decay", "Decay", "", "times", 0.25, 4, 1, {}},
        {ParamSpec::Linear, "noise", "Slap level", "", "%", 0, 200, 100, {}},
        {ParamSpec::Linear, "jingles", "Jingle level", "", "%", 0, 200, 100, {}},
        {ParamSpec::Linear, "brightness", "Brightness", "", "%", 0, 200, 100, {}},
        {ParamSpec::Linear, "spread", "Stereo spread", "", "%", 0, 100, 30, {}},
        {ParamSpec::Linear, "volume", "Volume", "", "dB", -60, 12, 0, {}},
    }, {{"Darbuka", {{"kit", 0}}}, {"Riqq", {{"kit", 1}}}, {"Daff", {{"kit", 2}}}, {"Drum kit", {{"kit", 3}}}}) { kits(); }
    double tailSeconds() const override { return 6; }
    std::string microtuning() const override { return "per-note"; }
protected:
    struct Voice {
        bool used = false; int64_t age = 0; int group = 0;
        double ph[kM], inc[kM]; float amp[kM], dec[kM];
        double drop = 0; float dropK = 1;
        float nz = 0, nzDec = 1, ji = 0, jiDec = 1, jHit = 0; int jNext = 0;
        double jph[kJ], jinc[kJ];
        Svf nf, jf;
        float gl = 1, gr = 1; int t = 0; float kill = 1, killK = 1;
        double hz0 = 0, cents = 0; int32_t id = 0;
    };
    void setup() override { level_.setTime(sr_, 20); }
    void clear() override { for (auto& v : v_) v.used = false; expr_ = 1; level_.snap((float)dbToGain(val(Vol))); }
    void changed() override { level_.set((float)dbToGain(val(Vol))); }
    void cc(int n, float x) override { if (n == 7 || n == 11) expr_ = x * x; }
    void note(const NoteEvent& e) override {
        if (e.type == NoteEvent::Choke) { for (auto& v : v_) if (v.used && v.id == e.voiceId) v.killK = 0.97f; return; }
        if (e.type != NoteEvent::On) return;              // drums ring by themselves
        const Kit& kit = kits()[(size_t)choice(KitP)];
        const Key* k = nullptr;
        for (auto& x : kit.keys) if (!k || std::abs(x.key - e.key) < std::abs(k->key - e.key)) k = &x;
        const Hit& h = k->h;
        // A key without a sound of its own borrows its neighbour's, a little retuned.
        double cents = e.cents + val(Tune) * 100 + clamp(e.key - k->key, -12, 12) * 100;
        if (h.group) for (auto& v : v_) if (v.used && v.group == h.group) v.killK = (float)std::exp(-1 / (0.004 * sr_));
        Voice* b = nullptr;
        for (auto& v : v_) if (!v.used) { b = &v; break; }
        if (!b) { b = &v_[0]; for (auto& v : v_) if (v.age < b->age) b = &v; }
        Voice& v = *b;
        v = Voice{};
        v.used = true; v.age = ++clock_; v.group = h.group; v.id = e.voiceId;
        // Kits played alike sound equally loud.
        static const float kEven[4] = {0.89f, 1.15f, 0.83f, 0.77f};
        // Frequencies of the first modes of a round membrane.
        static const double ratio[kM] = {1, 1.593, 2.136, 2.296, 2.653, 3.156};
        float vel = clamp(e.velocity, 0.0f, 1.0f), a = (0.15f + 0.85f * vel * vel) * kEven[choice(KitP)], br = val(Bright) / 100 * (0.5f + 0.6f * vel);
        for (int i = 0; i < kM; ++i) {
            double hz = h.hz * ratio[i] * centsToRatio(cents) * (1 + 0.004 * rng_.bipolar() * (i > 0));
            v.ph[i] = 0;
            v.inc[i] = hz < sr_ * 0.45 ? 2 * kPi * hz / sr_ : 0;
            v.amp[i] = h.hz > 0 && v.inc[i] > 0 ? a * h.tone * 0.5f * (i ? h.modes * br * std::pow(0.72f, (float)i) * (0.85f + 0.3f * rng_.unipolar()) : 1) : 0;
            double d = h.decay * val(Decay) / (1 + 0.45 * i);
            v.dec[i] = d > 0 ? (float)std::exp(-4.6 / (d * sr_)) : 0;
        }
        v.drop = h.drop * (0.6 + 0.4 * vel); v.dropK = (float)std::exp(-1 / (0.018 * sr_));
        v.nz = a * h.noise * val(Noise) / 100 * 0.9f; v.nzDec = h.noiseDecay > 0 ? (float)std::exp(-3 / (h.noiseDecay * sr_)) : 0;
        v.nf.set(Svf::BandPass, std::min(h.noiseHz * (0.5 + 0.5 * br * 1.2), sr_ * 0.4), h.noiseQ, 0, sr_);
        v.ji = a * h.jingle * val(Jingle) / 100 * 0.5f; v.jiDec = h.jingleDecay > 0 ? (float)std::exp(-3 / (h.jingleDecay * val(Decay) * sr_)) : 0;
        static const double jr[kJ] = {4230, 5610, 7120, 8890, 10900};
        for (int i = 0; i < kJ; ++i) { v.jph[i] = rng_.unipolar() * 6.28; v.jinc[i] = std::min(0.45 * sr_, jr[i] * (0.97 + 0.06 * rng_.unipolar())) * 2 * kPi / sr_; }
        v.jf.set(Svf::HighPass, 3500, 0.7, 0, sr_);
        float pan = val(Spread) / 100 * (((k->key * 7) % 11) / 5.0f - 1) * 0.6f;
        v.gl = std::sqrt(1 - pan); v.gr = std::sqrt(1 + pan);
    }
    void render(const float* const*, const float* const*, float* const* out, int n) override {
        for (auto& v : v_) {
            if (!v.used) continue;
            for (int i = 0; i < n; ++i) {
                double x = 0;
                if (v.drop > 1e-3) v.drop *= v.dropK;
                double bend = v.drop > 1e-3 ? 1 + v.drop * 0.0595 : 1;
                for (int k = 0; k < kM; ++k) {
                    if (v.amp[k] < 1e-6f) continue;
                    v.ph[k] += v.inc[k] * bend;
                    if (v.ph[k] > 2 * kPi) v.ph[k] -= 2 * kPi;
                    x += std::sin(v.ph[k]) * v.amp[k];
                    v.amp[k] *= v.dec[k];
                }
                if (v.nz > 1e-6f) { x += v.nf.run(rng_.bipolar()) * v.nz; v.nz *= v.nzDec; }
                if (v.ji > 1e-6f) {
                    // Loose metal discs strike each other at random moments.
                    if (--v.jNext <= 0) { v.jHit = 0.5f + 0.5f * rng_.unipolar(); v.jNext = (int)(sr_ * (0.004 + 0.02 * rng_.unipolar())); }
                    v.jHit *= 0.9975f;
                    double j = 0;
                    for (int k = 0; k < kJ; ++k) { v.jph[k] += v.jinc[k]; if (v.jph[k] > 2 * kPi) v.jph[k] -= 2 * kPi; j += std::sin(v.jph[k]); }
                    x += v.jf.run(j * 0.25 + rng_.bipolar() * 0.35) * v.ji * v.jHit;
                    v.ji *= v.jiDec;
                }
                v.kill *= v.killK;
                float y = (float)x * v.kill;
                out[0][i] += y * v.gl; out[1][i] += y * v.gr;
            }
            float left = v.nz + v.ji;
            for (float a : v.amp) left += a;
            if (left < 1e-5f || v.kill < 1e-5f) v.used = false;
        }
        for (int i = 0; i < n; ++i) { float g = level_.next() * expr_; out[0][i] *= g; out[1][i] *= g; }
    }
private:
    Voice v_[kV];
    int64_t clock_ = 0;
    float expr_ = 1;
    Rng rng_;
    Ramp level_;
};
}  // namespace
std::unique_ptr<Builtin> makePercussion() { return std::make_unique<Percussion>(); }
}  // namespace mq
