#include "voice.h"
#include <cstring>
#include "core/resample.h"

namespace mq {

// Eight-point windowed sinc: far cleaner than linear interpolation when a
// sample is pushed to a quarter tone, and still cheap for ninety voices.
namespace {
constexpr int kPh = 4096;
struct Kernel {
    float t[kPh + 1][8];
    Kernel() {
        for (int p = 0; p <= kPh; ++p) {
            double f = (double)p / kPh, s = 0, v[8];
            for (int k = 0; k < 8; ++k) {
                double d = k - 3 - f, u = d / 4;
                double w = std::fabs(u) >= 1 ? 0 : besselI0(6.0 * std::sqrt(1 - u * u)) / besselI0(6.0);
                v[k] = w * (std::fabs(d) < 1e-9 ? 1 : std::sin(kPi * d) / (kPi * d));
                s += v[k];
            }
            for (int k = 0; k < 8; ++k) t[p][k] = (float)(v[k] / s);
        }
    }
};
const Kernel& kernel() { static const Kernel k; return k; }
inline float dot8(const float* a, const float* b) {
#if defined(__SSE2__)
    __m128 s = _mm_add_ps(_mm_mul_ps(_mm_loadu_ps(a), _mm_loadu_ps(b)), _mm_mul_ps(_mm_loadu_ps(a + 4), _mm_loadu_ps(b + 4)));
    s = _mm_add_ps(s, _mm_movehl_ps(s, s));
    s = _mm_add_ss(s, _mm_shuffle_ps(s, s, 1));
    return _mm_cvtss_f32(s);
#else
    float y = 0;
    for (int k = 0; k < 8; ++k) y += a[k] * b[k];
    return y;
#endif
}
}  // namespace

const float* sincRow(double f) { return kernel().t[(int)(f * kPh + 0.5)]; }

void ZoneSynth::prepare(double sr) { sr_ = sr; kernel(); kill(); }
void ZoneSynth::kill() {
    for (auto& v : v_) v.z = nullptr;
    pedal_ = false; modWheel_ = 0; volume_ = expression_ = 1; pan_ = bend_ = 0;
}
int ZoneSynth::sounding() const { int n = 0; for (auto& v : v_) n += v.z != nullptr; return n; }

void ZoneSynth::start(const Zone& z, const NoteEvent& e) {
    if (z.offBy || z.group)
        for (auto& v : v_)
            if (v.z && v.id != e.voiceId && ((z.group && v.z->group == z.group && v.z->offBy == 0) || (v.z->offBy && v.z->offBy == z.group))) v.choking = true;
    Voice* best = nullptr;
    for (auto& v : v_) if (!v.z) { best = &v; break; }
    if (!best) {
        // Steal the quietest released voice, else the oldest one.
        double score = 1e300;
        for (auto& v : v_) {
            double s = (v.on || v.held ? 1e6 : 0) + (v.on || v.held ? (double)v.age * 1e-6 : v.level * v.vel);
            if (s < score) { score = s; best = &v; }
        }
    }
    Voice& v = *best;
    v = Voice{};
    v.z = &z;
    v.id = e.voiceId; v.key = e.key; v.age = ++clock_;
    v.on = true;
    v.pos = z.start;
    v.target = v.cents = (e.key - z.root) * z.track + z.tune + e.cents * z.track / 100;
    // SoundFont's own curve: 40 dB per tenfold velocity.
    float vel = std::pow(std::max(e.velocity, 0.004f), velCurve);
    v.vel = z.gain * (1 - z.velTrack + z.velTrack * vel * vel);
    float p = clamp(z.pan, -1.0f, 1.0f);
    v.gl = (float)std::cos((p + 1) * kPi / 4) * v.vel;
    v.gr = (float)std::sin((p + 1) * kPi / 4) * v.vel;
    if (z.dataR) { v.gl *= 1.41421356f; v.gr *= 1.41421356f; }
    v.filter = z.cutoff > 0 || cutoffShift != 0;
}
void ZoneSynth::release(Voice& v) {
    v.on = v.held = false;
    if (v.z->loop == Zone::OneShot) { v.on = true; return; }
    v.relFrom = (float)v.level;
    v.stage = 5; v.t = 0;
    v.mstage = 5; v.mt = 0;
}
void ZoneSynth::note(const NoteEvent& e) {
    if (!zones_) return;
    switch (e.type) {
    case NoteEvent::On: {
        float r = rng_.unipolar(), vel = clamp(e.velocity, 0.0f, 1.0f);
        int k = clamp((int)e.key, 0, 127), sq = seq_[k]++;
        // Voice stealing must not take a layer of the note being started.
        for (const Zone& z : *zones_)
            if (z.trigger == 0 && k >= z.loKey && k <= z.hiKey && vel >= z.loVel && vel <= z.hiVel && r >= z.loRand && r < z.hiRand + (z.hiRand >= 1) && sq % z.seqLength == z.seqPos - 1) start(z, e);
        break;
    }
    case NoteEvent::Off:
        for (auto& v : v_) if (v.z && v.on && v.id == e.voiceId && !v.held) { if (pedal_) { v.on = false; v.held = true; } else release(v); }
        break;
    case NoteEvent::Choke:
        for (auto& v : v_) if (v.z && v.id == e.voiceId) v.choking = true;
        break;
    case NoteEvent::Tune:
        for (auto& v : v_) if (v.z && v.id == e.voiceId) v.target = (e.key - v.z->root) * v.z->track + v.z->tune + e.cents * v.z->track / 100;
        break;
    }
}
void ZoneSynth::cc(int num, float v) {
    switch (num) {
    case 1: modWheel_ = v; break;
    case 7: volume_ = v * v; break;
    case 10: pan_ = v * 2 - 1; break;
    case 11: expression_ = v * v; break;
    case 64:
        pedal_ = v >= 0.5f;
        if (!pedal_) for (auto& x : v_) if (x.z && x.held) release(x);
        break;
    case 120: for (auto& x : v_) if (x.z) x.choking = true; break;
    case 123: for (auto& x : v_) if (x.z && x.on) release(x); break;
    case 129: bend_ = v * 200; break;
    }
}

// Stages: 0 delay, 1 attack, 2 hold, 3 decay, 4 sustain, 5 release. False
// when the envelope has run out.
bool ZoneSynth::stepEnv(const Env& e, int& st, double& level, double& t, double dt, bool expo, float rs, float as) {
    t += dt;
    for (;;) {
        switch (st) {
        case 0: if (t < e.delay) { level = 0; return true; } t -= e.delay; st = 1; break;
        case 1: { double a = e.attack * as; if (t < a) { level = t / a; return true; } t -= a; st = 2; break; }
        case 2: if (t < e.hold) { level = 1; return true; } t -= e.hold; st = 3; break;
        case 3: {
            // Decay and release times are for a fall of 100 dB, as in SF2.
            double target = e.sustain;
            if (expo) {
                double l = e.decay > 0.001 ? std::pow(10.0, -5.0 * t / e.decay) : 0;
                if (l > target && l > 1e-5) { level = l; return true; }
            } else if (e.decay > 0.001 && t < e.decay * (1 - target)) { level = 1 - t / e.decay; return true; }
            st = 4;
            break;
        }
        case 4: level = e.sustain; return level > 1e-5;
        default: {
            double r = std::max(0.004, (double)e.release * rs);
            if (expo) { level *= std::pow(10.0, -5.0 * dt / r); return level > 1e-5; }
            level = std::max(0.0, level - dt / r);
            return true;
        }
        }
    }
}

void ZoneSynth::run(Voice& v, float* l, float* r, int n) {
    const Zone& z = *v.z;
    const Kernel& K = kernel();
    double dt = n / sr_;
    float g0 = v.fresh ? -1 : (float)v.level;
    bool alive = stepEnv(z.amp, v.stage, v.level, v.t, dt, true, releaseScale, attackScale);
    if (v.stage == 0) { v.fresh = false; return; }
    float g1 = (float)v.level;
    if (g0 < 0) g0 = z.amp.attack * attackScale > 0.0015f ? 0 : g1;  // a plucked sample keeps its edge
    if (v.choking) { g1 = 0; alive = false; }
    stepEnv(z.mod, v.mstage, v.mlevel, v.mt, dt, false, releaseScale, 1);
    v.fresh = false;

    double glideK = glide > 0 ? 1 - std::exp(-dt / glide) : 1;
    v.cents += (v.target - v.cents) * glideK;
    if (std::fabs(v.target - v.cents) < 0.01) v.cents = v.target;
    v.vibT += dt;
    double c = v.cents + bend_ + z.modToPitch * v.mlevel;
    double depth = (v.vibT > z.vibDelay ? z.vibDepth : 0) + modWheel_ * 50 + vibrato * std::min(1.0, v.vibT * 2);
    if (depth != 0) {
        v.vibPh += 2 * kPi * (vibrato > 0 || z.vibRate <= 0 ? vibratoRate : z.vibRate) * dt;
        if (v.vibPh > 2 * kPi) v.vibPh -= 2 * kPi;
        c += depth * std::sin(v.vibPh);
    }
    double lfo = 0;
    if (z.lfoRate > 0 && v.vibT > z.lfoDelay) {
        v.lfoPh += 2 * kPi * z.lfoRate * dt;
        if (v.lfoPh > 2 * kPi) v.lfoPh -= 2 * kPi;
        lfo = std::sin(v.lfoPh);
        c += lfo * z.lfoToPitch;
    }
    double step = z.rate / sr_ * centsToRatio(c);
    if (!(step < 64)) step = 64;

    // Samples in front of the start and behind the end count as silence; a
    // loop wraps so that the seam is inaudible.
    bool looping = (z.loop == Zone::Forever || (z.loop == Zone::UntilRelease && v.stage != 5)) && z.loopEnd > z.loopStart + 1;
    double ls = z.loopStart, le = z.loopEnd, ll = le - ls;
    float buf[2][64];
    int ch = z.dataR ? 2 : 1, made = 0;
    for (; made < n; ++made) {
        if (looping) { while (v.pos >= le) v.pos -= ll; }
        else if (v.pos >= z.end) { alive = false; break; }
        int64_t ip = (int64_t)v.pos;
        double f = v.pos - (double)ip;
        const float* w = K.t[(int)(f * kPh + 0.5)];
        bool inside = ip - 3 >= (int64_t)z.start && ip + 5 < (looping ? (int64_t)z.loopEnd : (int64_t)z.end);
        for (int k = 0; k < ch; ++k) {
            const float* d = k ? z.dataR : z.data;
            if (inside) { buf[k][made] = dot8(w, d + ip - 3); continue; }
            float s[8];
            for (int j = 0; j < 8; ++j) {
                int64_t q = ip - 3 + j;
                if (looping && q >= (int64_t)z.loopEnd) q = z.loopStart + (q - z.loopStart) % (int64_t)(z.loopEnd - z.loopStart);
                s[j] = q >= (int64_t)z.start && q < (int64_t)z.end ? d[q] : 0;
            }
            buf[k][made] = dot8(w, s);
        }
        v.pos += step;
    }
    for (int k = 0; k < ch; ++k) for (int i = made; i < n; ++i) buf[k][i] = 0;

    if (v.filter) {
        double hz = (z.cutoff > 0 ? z.cutoff : 20000) * centsToRatio(z.modToCutoff * v.mlevel + lfo * z.lfoToCutoff + cutoffShift);
        if (hz < sr_ * 0.45) {
            // Trapezoidal state-variable filter: stable while it is swept.
            float g = (float)std::tan(kPi * std::max(20.0, hz) / sr_), q = (float)(0.70710678 * std::pow(10.0, std::max(0.0f, z.resonance) / 20));
            float kq = 1 / q, a1 = 1 / (1 + g * (g + kq)), a2 = g * a1, a3 = g * a2;
            for (int k = 0; k < ch; ++k) {
                float &s1 = k ? v.z1r : v.z1l, &s2 = k ? v.z2r : v.z2l;
                for (int i = 0; i < n; ++i) {
                    float v3 = buf[k][i] - s2, v1 = a1 * s1 + a2 * v3, v2 = s2 + a2 * s1 + a3 * v3;
                    s1 = 2 * v1 - s1; s2 = 2 * v2 - s2;
                    buf[k][i] = v2;
                }
            }
        }
    }
    float trem = lfo != 0 && z.lfoToGain != 0 ? (float)dbToGain(lfo * z.lfoToGain) : 1;
    float dg = (g1 - g0) / (float)n, g = g0;
    const float *a = buf[0], *b = buf[ch - 1];
    for (int i = 0; i < n; ++i) { g += dg; l[i] += a[i] * g * trem * v.gl; r[i] += b[i] * g * trem * v.gr; }
    if (!alive) v.z = nullptr;
}

void ZoneSynth::render(float* const* out, int n) {
    float gl = volume_ * expression_ * (float)(std::sqrt(2.0) * std::cos((pan_ + 1) * kPi / 4));
    float gr = volume_ * expression_ * (float)(std::sqrt(2.0) * std::sin((pan_ + 1) * kPi / 4));
    for (int at = 0; at < n;) {
        int m = std::min(32, n - at);
        memset(tmp_, 0, sizeof tmp_);
        for (auto& v : v_) if (v.z) run(v, tmp_[0], tmp_[1], m);
        for (int i = 0; i < m; ++i) { out[0][at + i] += tmp_[0][i] * gl; out[1][at + i] += tmp_[1][i] * gr; }
        at += m;
    }
}

}  // namespace mq
