// Filters shared by the effects.
#pragma once
#include "core/util.h"
namespace mq {

// Trapezoidal state-variable filter after Andrew Simper: keeps its shape and
// stays stable while its parameters move.
struct Svf {
    enum Type { LowPass, HighPass, Bell, LowShelf, HighShelf, BandPass, Notch, AllPass };
    double a1 = 1, a2 = 0, a3 = 0, m0 = 1, m1 = 0, m2 = 0, s1 = 0, s2 = 0;
    void set(Type t, double hz, double q, double db, double sr) {
        double A = std::pow(10.0, db / 40), g = std::tan(kPi * clamp(hz, 5.0, sr * 0.49) / sr), k = 1 / std::max(0.05, q);
        switch (t) {
        case LowPass: m0 = 0; m1 = 0; m2 = 1; break;
        case HighPass: m0 = 1; m1 = -k; m2 = -1; break;
        case BandPass: m0 = 0; m1 = k; m2 = 0; break;
        case Notch: m0 = 1; m1 = -k; m2 = 0; break;
        case AllPass: m0 = 1; m1 = -2 * k; m2 = 0; break;
        case Bell: k /= A; m0 = 1; m1 = k * (A * A - 1); m2 = 0; break;
        case LowShelf: g /= std::sqrt(A); m0 = 1; m1 = k * (A - 1); m2 = A * A - 1; break;
        case HighShelf: g *= std::sqrt(A); m0 = A * A; m1 = k * (1 - A) * A; m2 = 1 - A * A; break;
        }
        a1 = 1 / (1 + g * (g + k)); a2 = g * a1; a3 = g * a2;
    }
    void copy(const Svf& o) { a1 = o.a1; a2 = o.a2; a3 = o.a3; m0 = o.m0; m1 = o.m1; m2 = o.m2; }
    inline double run(double x) {
        double v3 = x - s2, v1 = a1 * s1 + a2 * v3, v2 = s2 + a2 * s1 + a3 * v3;
        s1 = 2 * v1 - s1; s2 = 2 * v2 - s2;
        return m0 * x + m1 * v1 + m2 * v2;
    }
    void clear() { s1 = s2 = 0; }
};

// One pole, for damping and smoothing.
struct OnePole {
    float a = 1, z = 0;
    void setHz(double hz, double sr) { a = (float)(1 - std::exp(-2 * kPi * std::min(hz, sr * 0.49) / sr)); }
    inline float lp(float x) { z += a * (x - z); return z; }
    inline float hp(float x) { z += a * (x - z); return x - z; }
};
// Moves a parameter exponentially to its target; exact at the end.
struct Glide {
    double cur = 0, target = 0, k = 1;
    void setTime(double ms, double stepsPerSecond) { k = 1 - std::exp(-1000 / (ms * stepsPerSecond)); }
    void snap(double v) { cur = target = v; }
    inline bool step() {
        if (cur == target) return false;
        cur += (target - cur) * k;
        if (std::fabs(cur - target) < 1e-5 * std::max(1.0, std::fabs(target))) cur = target;
        return true;
    }
};

}  // namespace mq
