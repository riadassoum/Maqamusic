#include "resample.h"
#include "util.h"

namespace mq {

thread_local bool tInAudio = false;

double besselI0(double x) {
    double s = 1, t = 1;
    for (int k = 1; k < 60; ++k) {
        t *= (x / (2 * k)) * (x / (2 * k));
        s += t;
        if (t < s * 1e-17) break;
    }
    return s;
}

const Sinc& Sinc::get() { static const Sinc s; return s; }

Sinc::Sinc() {
    const double beta = 9.0, cut = 0.93;
    auto h = [&](double d) {
        if (d >= kHalf) return 0.0;
        double w = besselI0(beta * std::sqrt(1 - (d / kHalf) * (d / kHalf))) / besselI0(beta);
        double a = kPi * cut * d;
        return w * cut * (a < 1e-9 ? 1.0 : std::sin(a) / a);
    };
    proto_.resize((size_t)kHalf * kPhases + 2);
    for (size_t i = 0; i < proto_.size(); ++i) proto_[i] = h((double)i / kPhases);
    tab_.resize((size_t)(kPhases + 2) * kTaps);
    for (int p = 0; p <= kPhases + 1; ++p) {
        double frac = std::min(1.0, (double)p / kPhases), sum = 0;
        for (int k = 0; k < kTaps; ++k) sum += h(std::fabs(k - (kHalf - 1) - frac));
        for (int k = 0; k < kTaps; ++k) tab_[(size_t)p * kTaps + k] = (float)(h(std::fabs(k - (kHalf - 1) - frac)) / sum);
    }
}

}  // namespace mq
