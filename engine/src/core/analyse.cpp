#include "analyse.h"
#include "util.h"

namespace mq {

// YIN (de Cheveigne and Kawahara 2002) on one window; returns 0 when the
// sound has no clear period.
static double yin(const float* x, int n, double rate) {
    int half = n / 2, lo = std::max(2, (int)(rate / 1600)), hi = std::min(half - 2, (int)(rate / 55));
    std::vector<double> d((size_t)hi + 2, 1.0);
    double run = 0;
    for (int t = 1; t <= hi + 1; ++t) {
        double s = 0;
        for (int i = 0; i < half; ++i) { double e = x[i] - x[i + t]; s += e * e; }
        run += s;
        d[(size_t)t] = run > 0 ? s * t / run : 1;
    }
    for (int t = lo; t <= hi; ++t) {
        if (d[(size_t)t] > 0.15) continue;
        while (t < hi && d[(size_t)t + 1] < d[(size_t)t]) ++t;
        double a = d[(size_t)t - 1], b = d[(size_t)t], c = d[(size_t)t + 1], q = a - 2 * b + c;
        return rate / (t + (q > 1e-12 ? clamp(0.5 * (a - c) / q, -1.0, 1.0) : 0));
    }
    return 0;
}

double pitchOf(const float* x, int n, double rate) {
    float pk = 0;
    for (int i = 0; i < n; ++i) pk = std::max(pk, std::fabs(x[i]));
    return pk < 1e-4f ? 0 : yin(x, n, rate);
}

Analysis analyseAudio(const std::vector<float>& x, double rate, double silenceDb) {
    Analysis r;
    float peak = 0;
    for (float v : x) peak = std::max(peak, std::fabs(v));
    r.peakDb = gainToDb(peak);
    const int hop = std::max(1, (int)(rate / 100));
    int n = (int)(x.size() / (size_t)hop);
    if (n < 3 || peak <= 0) { if (!x.empty()) r.silence.push_back({0, (double)x.size() / rate}); return r; }

    // Energy in 10 ms steps: silence, and attacks as sudden rises above the
    // recent level, in a high-passed copy so bass swells do not count.
    std::vector<double> e((size_t)n), h((size_t)n);
    for (int k = 0; k < n; ++k)
        for (int i = 0; i < hop; ++i) {
            size_t j = (size_t)(k * hop + i);
            double v = x[j], dv = j ? v - x[j - 1] : 0;
            e[(size_t)k] += v * v / hop;
            h[(size_t)k] += dv * dv / hop;
        }
    double floor2 = std::pow(10, silenceDb / 10);
    int s0 = -1;
    for (int k = 0; k <= n; ++k) {
        bool q = k < n && e[(size_t)k] < floor2;
        if (q && s0 < 0) s0 = k;
        if (!q && s0 >= 0) {
            if (k - s0 >= 20) r.silence.push_back({s0 * (double)hop / rate, k * (double)hop / rate});
            s0 = -1;
        }
    }
    double hp = *std::max_element(h.begin(), h.end());
    int last = -10;
    for (int k = 0; k < n; ++k) {
        double before = 0;
        int c = 0;
        for (int j = std::max(0, k - 4); j < k; ++j, ++c) before += h[(size_t)j];
        before = c ? before / c : 0;
        if (h[(size_t)k] > 3.0 * before + hp * 1e-4 && e[(size_t)k] > floor2 && k - last > 5) {
            // Refine to the first sample that stands out of the level before it.
            double lim = std::max(4 * std::sqrt(before), std::sqrt(h[(size_t)k]) * 0.5);
            size_t j = (size_t)(std::max(0, k - 1) * hop), je = (size_t)((k + 1) * hop);
            for (; j < je; ++j) if (j && std::fabs(x[j] - x[j - 1]) > lim) break;
            r.onsets.push_back((double)std::min(j, je) / rate);
            last = k;
        }
    }

    // Pitch every 20 ms on a copy brought down to about 12 kHz.
    int dec = std::max(1, (int)(rate / 12000));
    double dr = rate / dec;
    std::vector<float> y;
    y.reserve(x.size() / (size_t)dec + 1);
    double lp = 0, lp2 = 0, a = 1 - std::exp(-2 * kPi * std::min(3000.0, dr * 0.3) / rate);
    for (size_t i = 0; i < x.size(); ++i) { lp += a * (x[i] - lp); lp2 += a * (lp - lp2); if (i % (size_t)dec == 0) y.push_back((float)lp2); }
    int win = (int)(dr * 0.06), step = (int)(dr * 0.02);
    std::vector<double> f, at;
    // At most ten minutes: beyond that the question is too slow to ask live.
    for (size_t p = 0; p + (size_t)win < y.size() && f.size() < 30000; p += (size_t)step) {
        size_t k = std::min((size_t)(((double)p + win / 2) / dr * 100), (size_t)n - 1);
        f.push_back(e[k] < floor2 ? 0 : yin(&y[p], win, dr));
        at.push_back((double)p / dr);
    }
    for (size_t i = 0; i < f.size();) {
        if (f[i] <= 0) { ++i; continue; }
        size_t j = i + 1;
        double sum = 1200 * std::log2(f[i]), mean = sum;
        while (j < f.size() && f[j] > 0 && std::fabs(1200 * std::log2(f[j]) - mean) < 60) { sum += 1200 * std::log2(f[j]); ++j; mean = sum / (double)(j - i); }
        if (j - i >= 4) {
            std::vector<double> v(f.begin() + (long)i, f.begin() + (long)j);
            std::nth_element(v.begin(), v.begin() + (long)(v.size() / 2), v.end());
            PitchSpan s{at[i], at[j - 1] + win / dr, v[v.size() / 2], 0, 0};
            double key = 69 + 12 * std::log2(s.hz / 440);
            s.key = (int)std::lround(key);
            s.cents = (key - s.key) * 100;
            r.pitch.push_back(s);
        }
        i = j;
    }
    std::vector<double> v;
    for (double q : f) if (q > 0) v.push_back(q);
    if (!v.empty()) { std::nth_element(v.begin(), v.begin() + (long)(v.size() / 2), v.end()); r.hz = v[v.size() / 2]; }
    return r;
}

}  // namespace mq
