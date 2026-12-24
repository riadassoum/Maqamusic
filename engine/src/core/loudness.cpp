#include "loudness.h"
#include <cmath>
#include <cstring>
#include "resample.h"
#include "util.h"

namespace mq {

const TruePeak::Row* TruePeak::table() {
    static Row t[4];
    static const bool done = [] {
        // Kaiser-windowed sinc; phase 0 is the sample itself.
        for (int p = 0; p < 4; ++p) {
            double sum = 0, v[kTaps];
            for (int k = 0; k < kTaps; ++k) {
                double d = k - (kTaps / 2 - 1) - p / 4.0, u = d / (kTaps / 2);
                double w = std::fabs(u) >= 1 ? 0 : besselI0(7.0 * std::sqrt(1 - u * u)) / besselI0(7.0);
                v[k] = w * (std::fabs(d) < 1e-9 ? 1 : std::sin(kPi * d) / (kPi * d));
                sum += v[k];
            }
            for (int k = 0; k < kTaps; ++k) t[p][k] = (float)(v[k] / sum);
        }
        return true;
    }();
    (void)done;
    return t;
}
TruePeak::TruePeak() : c_(table()) { reset(); }
void TruePeak::reset() { memset(h_, 0, sizeof h_); pos_ = 0; }

void LoudnessMeter::prepare(double sr) {
    // The standard gives both filters at 48 kHz only; these are the analogue
    // prototypes behind them, so other rates measure the same.
    double f0 = 1681.974450955533, G = 3.999843853973347, Q = 0.7071752369554196;
    double K = std::tan(kPi * f0 / sr), Vh = std::pow(10.0, G / 20.0), Vb = std::pow(Vh, 0.4996667741545416);
    double a0 = 1 + K / Q + K * K;
    Biquad p, r;
    p.b0 = (Vh + Vb * K / Q + K * K) / a0; p.b1 = 2 * (K * K - Vh) / a0; p.b2 = (Vh - Vb * K / Q + K * K) / a0;
    p.a1 = 2 * (K * K - 1) / a0; p.a2 = (1 - K / Q + K * K) / a0;
    f0 = 38.13547087602444; Q = 0.5003270373238773;
    K = std::tan(kPi * f0 / sr);
    a0 = 1 + K / Q + K * K;
    r.b0 = 1; r.b1 = -2; r.b2 = 1; r.a1 = 2 * (K * K - 1) / a0; r.a2 = (1 - K / Q + K * K) / a0;
    for (int c = 0; c < 2; ++c) { pre_[c] = p; rlb_[c] = r; }
    hop_ = (int)std::lround(sr / 10);
    hist_.assign(kBins, 0);
    energy_.assign(kBins, 0);
    reset();
}
void LoudnessMeter::reset() {
    for (int c = 0; c < 2; ++c) { pre_[c].z1 = pre_[c].z2 = rlb_[c].z1 = rlb_[c].z2 = 0; peak_[c].reset(); }
    fill_ = 0; acc_ = 0; ringPos_ = ringCount_ = 0; peakMax_ = 0;
    std::fill(hist_.begin(), hist_.end(), 0u);
    std::fill(energy_.begin(), energy_.end(), 0.0);
    m_ = s_ = i_ = tp_ = -150.0;
}
static double lufs(double e) { return e <= 1e-15 ? -150.0 : -0.691 + 10 * std::log10(e); }

void LoudnessMeter::step() {
    ring_[ringPos_] = acc_ / hop_;
    ringPos_ = (ringPos_ + 1) % 30;
    if (ringCount_ < 30) ++ringCount_;
    acc_ = 0; fill_ = 0;
    auto mean = [&](int n) {
        double s = 0;
        for (int k = 1; k <= std::min(n, ringCount_); ++k) s += ring_[(ringPos_ + 30 - k) % 30];
        return s / n;
    };
    double e = mean(4), l = lufs(e);
    m_.store(l, std::memory_order_relaxed);
    s_.store(lufs(mean(30)), std::memory_order_relaxed);
    if (ringCount_ >= 4 && l > -70.0) {
        int b = clamp((int)((l + 70.0) * 20.0), 0, kBins - 1);
        ++hist_[(size_t)b];
        energy_[(size_t)b] += e;
        double sum = 0; uint64_t n = 0;
        for (int k = 0; k < kBins; ++k) { sum += energy_[(size_t)k]; n += hist_[(size_t)k]; }
        double gate = lufs(sum / (double)n) - 10.0;
        int g = clamp((int)std::floor((gate + 70.0) * 20.0), 0, kBins - 1);
        sum = 0; n = 0;
        for (int k = g; k < kBins; ++k) { sum += energy_[(size_t)k]; n += hist_[(size_t)k]; }
        i_.store(n ? lufs(sum / (double)n) : -150.0, std::memory_order_relaxed);
    }
}
void LoudnessMeter::process(const float* l, const float* r, int n) {
    for (int i = 0; i < n; ++i) {
        double a = rlb_[0].run(pre_[0].run(l[i])), b = rlb_[1].run(pre_[1].run(r[i]));
        acc_ += a * a + b * b;
        peakMax_ = std::max(peakMax_, std::max(peak_[0].push(l[i]), peak_[1].push(r[i])));
        if (++fill_ >= hop_) step();
    }
    tp_.store(gainToDb(peakMax_), std::memory_order_relaxed);
}

}  // namespace mq
