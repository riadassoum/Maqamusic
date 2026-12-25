// Virtual-analogue synthesizer: two band-limited oscillators, noise, a
// state-variable filter, two envelopes and an LFO.
#include <cstring>
#include "filters.h"
#include "registry.h"
#include "violin.h"
namespace mq {
namespace {

// Polynomial correction around a step, which removes most of the aliasing of
// a naive saw or square.
inline double blep(double t, double dt) {
    if (t < dt) { t /= dt; return t + t - t * t - 1; }
    if (t > 1 - dt) { t = (t - 1) / dt; return t * t + t + t + 1; }
    return 0;
}

// Four resonances of a wooden body, shared by the bowed and blown presets.
struct Body {
    Svf f[4];
    void prepare(double sr) {
        static const double hz[4] = {285, 470, 1050, 2700}, q[4] = {6, 5, 3, 2.2}, db[4] = {9, 7, 5, 8};
        for (int i = 0; i < 4; ++i) f[i].set(Svf::Bell, hz[i], q[i], db[i], sr);
    }
    void clear() { for (auto& x : f) x.clear(); }
    inline double run(double x) { for (auto& b : f) x = b.run(x); return x; }
};

class Analog : public Builtin {
    enum P { Wave1, Wave2, Semi2, Detune, Mix2, Pulse, Noise, Cutoff, Res, FEnv, FAtt, FDec, FSus, Track, Att, Dec, Sus, Rel, Vib, VibHz, VibDelay, Trem, BodyMix, Glide_, Drift, Spread, Vol, Source };
    static constexpr int kV = 32, kStep = 16;
public:
    Analog() : Builtin("analog", "Analog synthesizer", "Instrument", true, {
        {ParamSpec::Choice, "wave1", "Oscillator 1 wave", "Oscillators", "", 0, 3, 0, {"Saw", "Pulse", "Triangle", "Sine"}},
        {ParamSpec::Choice, "wave2", "Oscillator 2 wave", "Oscillators", "", 0, 3, 0, {"Saw", "Pulse", "Triangle", "Sine"}},
        {ParamSpec::Linear, "semitones2", "Oscillator 2 semitones", "Oscillators", "semitones", -24, 24, 0, {}},
        {ParamSpec::Linear, "detune", "Detune", "Oscillators", "cents", 0, 50, 7, {}},
        {ParamSpec::Linear, "mix2", "Oscillator 2 level", "Oscillators", "%", 0, 100, 50, {}},
        {ParamSpec::Linear, "pulse", "Pulse width", "Oscillators", "%", 5, 95, 50, {}},
        {ParamSpec::Linear, "noise", "Breath noise", "Oscillators", "%", 0, 100, 0, {}},
        {ParamSpec::Log, "cutoff", "Filter cutoff", "Filter", "Hz", 40, 18000, 6000, {}},
        {ParamSpec::Linear, "resonance", "Resonance", "Filter", "%", 0, 100, 10, {}},
        {ParamSpec::Linear, "filterEnv", "Filter envelope", "Filter", "semitones", -48, 72, 0, {}},
        {ParamSpec::Log, "filterAttack", "Filter attack", "Filter", "ms", 1, 5000, 5, {}},
        {ParamSpec::Log, "filterDecay", "Filter decay", "Filter", "ms", 5, 10000, 400, {}},
        {ParamSpec::Linear, "filterSustain", "Filter sustain", "Filter", "%", 0, 100, 50, {}},
        {ParamSpec::Linear, "filterTrack", "Filter follows key", "Filter", "%", 0, 100, 50, {}},
        {ParamSpec::Log, "attack", "Attack", "Loudness", "ms", 1, 5000, 5, {}},
        {ParamSpec::Log, "decay", "Decay", "Loudness", "ms", 5, 10000, 300, {}},
        {ParamSpec::Linear, "sustain", "Sustain", "Loudness", "%", 0, 100, 80, {}},
        {ParamSpec::Log, "release", "Release", "Loudness", "ms", 5, 10000, 250, {}},
        {ParamSpec::Linear, "vibrato", "Vibrato depth", "Movement", "cents", 0, 100, 0, {}},
        {ParamSpec::Linear, "vibratoRate", "Vibrato speed", "Movement", "Hz", 0.5, 12, 5.2, {}},
        {ParamSpec::Linear, "vibratoDelay", "Vibrato delay", "Movement", "ms", 0, 2000, 300, {}},
        {ParamSpec::Linear, "tremolo", "Tremolo depth", "Movement", "%", 0, 100, 0, {}},
        {ParamSpec::Linear, "body", "Wooden body", "Tone", "%", 0, 100, 0, {}},
        {ParamSpec::Linear, "glide", "Glide", "", "ms", 0, 1000, 0, {}},
        {ParamSpec::Linear, "drift", "Analog drift", "", "cents", 0, 10, 0, {}},
        {ParamSpec::Linear, "spread", "Stereo spread", "", "%", 0, 100, 30, {}},
        {ParamSpec::Linear, "volume", "Volume", "", "dB", -60, 12, 0, {}},
        {ParamSpec::Choice, "source", "Sound source", "Oscillators", "", 0, 1, 0, {"Oscillators", "Recorded violin"}},
    }, {
        {"Clear tone", {{"detune", 0}, {"mix2", 0}, {"cutoff", 5000}, {"spread", 0}, {"volume", 0.1}}},
        {"Warm lead", {{"wave1", 0}, {"wave2", 0}, {"detune", 9}, {"cutoff", 2500}, {"filterEnv", 18}, {"glide", 30}, {"vibrato", 12}, {"volume", 1.3}}},
        {"Ney", {{"wave1", 3}, {"wave2", 2}, {"semitones2", 0}, {"detune", 0}, {"mix2", 35}, {"noise", 30}, {"cutoff", 2600}, {"resonance", 5}, {"filterTrack", 70}, {"filterEnv", 6}, {"attack", 70}, {"filterAttack", 90}, {"sustain", 90}, {"release", 180}, {"vibrato", 14}, {"vibratoRate", 5}, {"vibratoDelay", 500}, {"tremolo", 8}, {"glide", 25}, {"spread", 0}, {"volume", -0.1}}},
        {"Violin", {{"source", 1}, {"cutoff", 18000}, {"filterEnv", 0}, {"attack", 3}, {"sustain", 100}, {"release", 170}, {"vibrato", 14}, {"vibratoDelay", 0}, {"glide", 55}, {"spread", 0}, {"wave1", 0}, {"wave2", 0}, {"mix2", 20}, {"detune", 2}, {"volume", -10.2}}},
        {"Violin section", {{"wave1", 0}, {"wave2", 0}, {"detune", 14}, {"mix2", 90}, {"cutoff", 4500}, {"attack", 200}, {"sustain", 95}, {"release", 450}, {"vibrato", 12}, {"body", 70}, {"drift", 4}, {"spread", 90}, {"volume", -0.9}}},
        {"Drone", {{"wave1", 0}, {"wave2", 0}, {"semitones2", -12}, {"detune", 4}, {"mix2", 80}, {"cutoff", 900}, {"resonance", 15}, {"filterTrack", 30}, {"attack", 900}, {"sustain", 100}, {"release", 1500}, {"tremolo", 6}, {"vibratoRate", 0.5}, {"drift", 3}, {"spread", 60}, {"volume", 6.2}}},
        {"Pad", {{"wave1", 0}, {"wave2", 1}, {"detune", 12}, {"cutoff", 1400}, {"filterEnv", 12}, {"filterAttack", 1500}, {"attack", 700}, {"sustain", 90}, {"release", 1800}, {"drift", 4}, {"spread", 80}, {"volume", 1.7}}},
        {"Bass", {{"wave1", 0}, {"wave2", 1}, {"semitones2", -12}, {"detune", 4}, {"cutoff", 420}, {"resonance", 25}, {"filterEnv", 30}, {"filterDecay", 260}, {"filterSustain", 15}, {"sustain", 70}, {"release", 90}, {"spread", 0}, {"volume", 3.7}}},
        {"Reed", {{"wave1", 1}, {"wave2", 1}, {"pulse", 25}, {"detune", 3}, {"mix2", 40}, {"noise", 4}, {"cutoff", 3200}, {"attack", 40}, {"sustain", 95}, {"release", 90}, {"vibrato", 10}, {"body", 35}, {"glide", 15}, {"volume", -2.5}}},
        {"Organ", {{"wave1", 3}, {"wave2", 3}, {"semitones2", 12}, {"detune", 0}, {"mix2", 70}, {"cutoff", 9000}, {"attack", 6}, {"sustain", 100}, {"release", 60}, {"tremolo", 10}, {"vibratoRate", 6.4}, {"volume", -2.3}}},
        {"Plucked synth", {{"wave1", 0}, {"wave2", 1}, {"detune", 6}, {"cutoff", 700}, {"resonance", 20}, {"filterEnv", 42}, {"filterDecay", 220}, {"filterSustain", 0}, {"decay", 700}, {"sustain", 0}, {"release", 300}, {"volume", 5.6}}},
    }) {}
    double tailSeconds() const override { return 10; }
    bool loadPreset(int i) override { bool ok = Builtin::loadPreset(i); settled(); return ok; }
    bool loadState(const uint8_t* d, size_t n) override { bool ok = Builtin::loadState(d, n); settled(); return ok; }
    // Without the recordings the violin falls back on the oscillators.
    void settled() override {
        std::string why;
        if (!violin_.load() && getParam(Source) >= 0.5) violin_.store(ViolinData::get(why));
    }
protected:
    const ViolinData* recorded() const { return choice(Source) == 1 ? violin_.load(std::memory_order_acquire) : nullptr; }
    BowedViolin::Settings bow() const { return {val(Att) / 1000, val(Rel) / 1000, val(Vib), val(VibDelay) / 1000, val(Glide_) / 1000, val(Cutoff)}; }
    struct Voice {
        bool used = false, on = false, held = false, choke = false, fresh = true;
        int32_t id = 0; int64_t age = 0;
        double key = 60, cents = 0, cur = 0, ph1 = 0, ph2 = 0, tri1 = 0, tri2 = 0, t = 0;
        double inc1 = 0, inc2 = 0, dinc1 = 0, dinc2 = 0;
        float vel = 1, amp = 0, fenv = 0, gl = 1, gr = 1, g = 0, dg = 0;
        int as = 0, fs = 0;
        double driftNow = 0;
        Svf f, f2; Body body;
        Rng rng;
    };
    void setup() override { settled(); bow_.prepare(sr_); for (auto& v : v_) v.body.prepare(sr_); level_.setTime(sr_, 20); }
    void clear() override { bow_.clear(); for (auto& v : v_) v.used = false; wheel_ = 0; bend_ = 0; pedal_ = false; expr_ = 1; lfo_ = 0; last_ = -1; level_.snap((float)dbToGain(val(Vol))); left_ = 0; cut_ = std::log2(val(Cutoff)); }
    void changed() override { level_.set((float)dbToGain(val(Vol))); }
    void note(const NoteEvent& e) override {
        if (const ViolinData* d = recorded()) {
            bow_.note(*d, e, bow());
            if (e.type == NoteEvent::On) return;
        }
        if (e.type == NoteEvent::On) {
            Voice* b = nullptr;
            for (auto& v : v_) if (!v.used) { b = &v; break; }
            if (!b) { double s = 1e30; for (auto& v : v_) { double q = (v.on ? 1e3 : 0) + v.amp * v.vel + (double)v.age * 1e-9; if (q < s) { s = q; b = &v; } } }
            Body body = b->body;
            uint32_t seed = b->rng.s + 0x9E3779B9u * (uint32_t)(b - v_ + 1);
            *b = Voice{};
            b->body = body; b->body.clear();
            b->rng.s = seed ? seed : 1;
            b->used = b->on = true;
            b->id = e.voiceId; b->age = ++clock_;
            b->key = e.key; b->cents = e.cents;
            double target = e.key * 100 + e.cents;
            b->cur = val(Glide_) > 0.5f && last_ >= 0 ? last_ : target;
            last_ = target;
            b->vel = 0.25f + 0.75f * e.velocity * e.velocity;
            b->ph1 = b->rng.unipolar(); b->ph2 = b->rng.unipolar();
            float pan = val(Spread) / 100 * 0.7f * b->rng.bipolar();
            b->gl = std::sqrt(1 - pan); b->gr = std::sqrt(1 + pan);
            left_ = 0;                                     // the new voice starts now, not at the next step
            return;
        }
        for (auto& v : v_) {
            if (!v.used || v.id != e.voiceId) continue;
            if (e.type == NoteEvent::Off && v.on) { if (pedal_) v.held = true; else { v.on = false; v.as = v.fs = 3; } }
            else if (e.type == NoteEvent::Choke) v.choke = true;
            else if (e.type == NoteEvent::Tune) { v.key = e.key; v.cents = e.cents; }
        }
    }
    void cc(int n, float x) override {
        if (n == 1) wheel_ = x;
        else if (n == 11 || n == 7) expr_ = x * x;
        else if (n == 64) { pedal_ = x >= 0.5f; bow_.pedal(pedal_); if (!pedal_) for (auto& v : v_) if (v.used && v.held) { v.held = false; v.on = false; v.as = v.fs = 3; } }
        else if (n == 129) bend_ = x * 200;
    }
    // One control step of an envelope: linear attack, exponential fall.
    static void env(int& st, float& y, bool, double dt, float a, float d, float s, float r) {
        if (st == 0) { y += (float)(dt / a); if (y >= 1) { y = 1; st = 1; } }
        else if (st < 3) y += (s - y) * (float)(1 - std::exp(-4.6 * dt / d));
        else y *= (float)std::exp(-4.6 * dt / r);
    }
    void control() {
        double dt = kStep / sr_;
        lfo_ += 2 * kPi * val(VibHz) * dt;
        if (lfo_ > 2 * kPi) lfo_ -= 2 * kPi;
        double s = std::sin(lfo_), glide = val(Glide_) > 0.5f ? 1 - std::exp(-3 * dt * 1000 / val(Glide_)) : 1;
        // The louder oscillator is detuned less, so the pair is centred on the note.
        double m2 = val(Mix2) / 100, share = m2 / (1 + 0.5 * m2);
        cut_ += (std::log2(val(Cutoff)) - cut_) * 0.05;
        for (auto& v : v_) {
            if (!v.used) continue;
            double target = v.key * 100 + v.cents;
            v.cur += (target - v.cur) * glide;
            if (std::fabs(target - v.cur) < 0.02) v.cur = target;
            v.t += dt;
            double vib = std::min(1.0, std::max(0.0, (v.t * 1000 - val(VibDelay)) / 300)) * val(Vib) + wheel_ * 50;
            v.driftNow += (v.rng.bipolar() * 40 - v.driftNow) * dt * 0.6;
            double c = v.cur - 6900 + bend_ + vib * s, dr = clamp(v.driftNow, -1.0, 1.0) * val(Drift);
            double f1 = 440 * std::exp2((c + dr - val(Detune) * share) / 1200) / sr_, f2 = 440 * std::exp2((c - dr + val(Detune) * (1 - share) + std::round(val(Semi2)) * 100) / 1200) / sr_;
            f1 = std::min(f1, 0.45); f2 = std::min(f2, 0.45);
            if (v.fresh) { v.inc1 = f1; v.inc2 = f2; }
            v.dinc1 = (f1 - v.inc1) / kStep; v.dinc2 = (f2 - v.inc2) / kStep;
            env(v.as, v.amp, v.on, dt, val(Att) / 1000, val(Dec) / 1000, val(Sus) / 100, val(Rel) / 1000);
            env(v.fs, v.fenv, v.on, dt, val(FAtt) / 1000, val(FDec) / 1000, val(FSus) / 100, val(Rel) / 1000);
            float g = v.choke ? 0 : v.amp * v.vel * (1 - val(Trem) / 200 * (1 + (float)s)) * 0.22f;
            v.dg = (g - v.g) / kStep;
            double hz = std::exp2(cut_ + (val(FEnv) * v.fenv + val(Track) / 100 * (v.cur / 100 - 60)) / 12);
            double q = 0.5 * std::pow(24.0, val(Res) / 100);
            v.f.set(Svf::LowPass, clamp(hz, 20.0, sr_ * 0.45), q, 0, sr_);
            v.f2.set(Svf::LowPass, clamp(hz, 20.0, sr_ * 0.45), 0.6, 0, sr_);
            v.fresh = false;
        }
    }
    static inline double wave(int w, double p, double dt, double pw, double& tri) {
        switch (w) {
        case 0: return 2 * p - 1 - blep(p, dt);
        case 1: { double y = p < pw ? 1 : -1, q = p - pw; if (q < 0) q += 1; return y + blep(p, dt) - blep(q, dt) - (2 * pw - 1); }
        case 2: { double y = p < 0.5 ? 1 : -1, q = p < 0.5 ? p + 0.5 : p - 0.5; y += blep(p, dt) - blep(q, dt); tri = 4 * dt * y + (1 - 4 * dt * 0.01) * tri; return tri; }
        default: return std::sin(2 * kPi * p);
        }
    }
    void render(const float* const*, const float* const*, float* const* out, int n) override {
        if (const ViolinData* d = recorded()) bow_.render(*d, out, n, bow(), bend_, wheel_);
        int w1 = choice(Wave1), w2 = choice(Wave2);
        for (int at = 0; at < n;) {
            if (left_ == 0) { control(); left_ = kStep; }
            int m = std::min(left_, n - at);
            double pw = val(Pulse) / 100, m2 = val(Mix2) / 100, m1 = 1 - 0.5 * m2, nz = val(Noise) / 100, bd = val(BodyMix) / 100;
            for (auto& v : v_) {
                if (!v.used) continue;
                for (int i = 0; i < m; ++i) {
                    v.inc1 += v.dinc1; v.inc2 += v.dinc2;
                    v.ph1 += v.inc1; if (v.ph1 >= 1) v.ph1 -= 1;
                    v.ph2 += v.inc2; if (v.ph2 >= 1) v.ph2 -= 1;
                    double x = m1 * wave(w1, v.ph1, v.inc1, pw, v.tri1);
                    if (m2 > 0) x += m2 * wave(w2, v.ph2, v.inc2, pw, v.tri2);
                    if (nz > 0) x += nz * v.rng.bipolar();
                    x = v.f2.run(v.f.run(x));
                    if (bd > 0) x += bd * (0.6 * v.body.run(x) - x);
                    v.g += v.dg;
                    float y = (float)x * v.g;
                    out[0][at + i] += y * v.gl;
                    out[1][at + i] += y * v.gr;
                }
            }
            at += m;
            left_ -= m;
            if (left_ == 0)
                for (auto& v : v_) if (v.used && ((v.as == 3 && v.amp < 2e-5f) || (v.choke && v.g < 1e-6f) || (v.as > 0 && v.as < 3 && val(Sus) <= 0 && v.amp < 2e-5f))) v.used = false;
        }
        for (int i = 0; i < n; ++i) { float g = level_.next() * expr_; out[0][i] *= g; out[1][i] *= g; }
    }
private:
    Voice v_[kV];
    int64_t clock_ = 0;
    int left_ = 0;
    double lfo_ = 0, last_ = -1, cut_ = 12, bend_ = 0;
    float wheel_ = 0, expr_ = 1;
    bool pedal_ = false;
    Ramp level_;
    std::atomic<const ViolinData*> violin_{nullptr};
    BowedViolin bow_;
};
}  // namespace
std::unique_ptr<Builtin> makeAnalog() { return std::make_unique<Analog>(); }
}  // namespace mq
