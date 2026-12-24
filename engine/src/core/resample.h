// Windowed-sinc interpolation. Position-based and stateless, so the result
// does not depend on how playback is cut into blocks.
#pragma once
#include <cmath>
#include <vector>

namespace mq {

class Sinc {
public:
    static constexpr int kHalf = 16, kTaps = 32, kPhases = 512;
    static const Sinc& get();
    // How many source samples each side of the position are needed for a step.
    static int reach(double step) { return step <= 1.0 ? kHalf : (int)std::ceil(kHalf * step) + 1; }
    // x[0] is the sample at floor(position); x must be valid for +-reach.
    float at(const float* x, double frac, double step) const {
        if (step <= 1.0) {
            double p = frac * kPhases;
            int i = (int)p;
            float f = (float)(p - i);
            const float *a = &tab_[(size_t)i * kTaps], *b = a + kTaps;
            const float* s = x - (kHalf - 1);
            float y0 = 0, y1 = 0;
            for (int k = 0; k < kTaps; ++k) { y0 += a[k] * s[k]; y1 += b[k] * s[k]; }
            return y0 + (y1 - y0) * f;
        }
        int r = reach(step);
        double inv = 1.0 / step;
        double y = 0;
        for (int k = -r + 1; k <= r; ++k) {
            double d = std::fabs((k - frac) * inv);
            if (d >= kHalf) continue;
            double q = d * kPhases;
            int i = (int)q;
            double f = q - i;
            y += x[k] * (proto_[(size_t)i] + (proto_[(size_t)i + 1] - proto_[(size_t)i]) * f);
        }
        return (float)(y * inv);
    }
private:
    Sinc();
    std::vector<float> tab_;     // (kPhases + 1) x kTaps, plus one spare row
    std::vector<double> proto_;  // one-sided kernel
};

double besselI0(double x);

}  // namespace mq
