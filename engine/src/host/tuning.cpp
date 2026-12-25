// Finds out by listening which tuning route a plug-in honours.
#include <algorithm>
#include <cmath>
#include "host/base.h"
#include "host/host.h"
#include "host/voices.h"

namespace mq::host {
namespace {

constexpr double kRate = 48000;
constexpr int kBlock = 512;
constexpr double kPi = 3.14159265358979323846;

struct Note { int id, key; double cents; int atBlock; };

// Mono sum of the plug-in playing the notes from a clean start.
bool render(IPlugin& p, const std::vector<Note>& notes, int blocks, std::vector<float>& out) {
    std::string err;
    if (!p.prepare(kRate, kBlock, err)) return false;
    p.reset();
    std::vector<float> l(kBlock), r(kBlock), z(kBlock, 0.f);
    const float* in[] = {z.data(), z.data()};
    float* o[] = {l.data(), r.data()};
    TransportInfo t{kRate, 120, 0, 0, 0, 0, 0, 4, 4, false, false, false};
    out.clear();
    for (int b = 0; b < blocks; ++b) {
        std::vector<NoteEvent> ev;
        for (auto& n : notes) if (n.atBlock == b) ev.push_back({0, NoteEvent::On, n.id, int16_t(n.key), 0.8f, float(n.cents), 0});
        ProcessData d{kBlock, in, o, 2, 2, ev.data(), int(ev.size()), nullptr, 0, nullptr, 0, &t};
        p.process(d);
        t.samplePos += kBlock;
        for (int i = 0; i < kBlock; ++i) out.push_back(0.5f * (l[size_t(i)] + r[size_t(i)]));
    }
    return p.alive();
}

// Fundamental by normalised autocorrelation around the expected pitch, refined
// between samples; 0 when there is no clear one.
double pitchNear(const std::vector<float>& x, size_t from, size_t n, double expect) {
    if (from + n > x.size()) return 0;
    const float* s = x.data() + from;
    double mean = 0, energy = 0;
    for (size_t i = 0; i < n; ++i) mean += s[i];
    mean /= double(n);
    for (size_t i = 0; i < n; ++i) energy += (s[i] - mean) * (s[i] - mean);
    if (energy / double(n) < 1e-9) return 0;  // -90 dB
    auto corr = [&](int lag) {
        double c = 0, a = 0, b = 0;
        for (size_t i = 0; i + size_t(lag) < n; ++i) { double u = s[i] - mean, v = s[i + size_t(lag)] - mean; c += u * v; a += u * u; b += v * v; }
        return a > 0 && b > 0 ? c / std::sqrt(a * b) : 0;
    };
    // First near one period (three semitones either way), then over many periods
    // for precision.
    auto peak = [&](double centre, double width, double& value) {
        int lo = std::max(2, int(centre - width)), hi = int(centre + width) + 1, best = lo;
        std::vector<double> c;
        for (int l = lo - 1; l <= hi + 1; ++l) c.push_back(corr(l));
        for (int l = lo; l <= hi; ++l) if (c[size_t(l - lo + 1)] > c[size_t(best - lo + 1)]) best = l;
        double y0 = c[size_t(best - lo)], y1 = c[size_t(best - lo + 1)], y2 = c[size_t(best - lo + 2)];
        value = y1;
        double den = y0 - 2 * y1 + y2;
        return best + (den < 0 ? 0.5 * (y0 - y2) / den : 0);
    };
    double period = kRate / expect, v;
    double got = peak(period, period * 0.19, v);
    if (v < 0.8) return 0;
    for (int k = 4; k * got < double(n) / 2 && k <= 32; k *= 2) {
        double vk, g = peak(got * k, std::max(1.5, got * 0.2), vk) / k;
        if (vk < 0.6) break;
        got = g;
    }
    return kRate / got;
}

double cents(double a, double b) { return 1200 * std::log2(a / b); }
double hz(double key) { return 440 * std::pow(2, (key - 69) / 12); }

double level(const std::vector<float>& x, size_t from, size_t n, double f) {
    double re = 0, im = 0;
    for (size_t i = 0; i < n && from + i < x.size(); ++i) {
        double w = 0.5 - 0.5 * std::cos(2 * kPi * double(i) / double(n)), a = 2 * kPi * f * double(i) / kRate;
        re += w * x[from + i] * std::cos(a);
        im += w * x[from + i] * std::sin(a);
    }
    return std::sqrt(re * re + im * im) / double(n);
}

struct Probe {
    IPlugin& p;
    int key = 60;
    size_t from = 0, n = 0;
    int blocks = 0;
    double base = 0;

    double measure(double c) {
        std::vector<float> x;
        if (!render(p, {{1, key, c, 0}}, blocks, x)) return 0;
        return pitchNear(x, from, n, base > 0 ? base * std::pow(2, c / 1200) : hz(key));
    }
    bool findBase() {
        // A quick decay needs an early look, a slow pad a late one.
        for (double start : {0.15, 0.03, 0.8})
            for (int k : {60, 72, 48}) {
                key = k;
                from = size_t(start * kRate);
                n = size_t(0.35 * kRate);
                blocks = int((from + n) / kBlock) + 2;
                base = 0;
                double a = measure(0);
                if (a <= 0) continue;
                base = a;
                double b = measure(0);
                if (b > 0 && std::fabs(cents(a, b)) < 3) return true;  // repeatable
            }
        return false;
    }
    // Shift in cents produced by asking for +50, or NAN.
    double shift() { double f = measure(50); return f > 0 ? cents(f, base) : NAN; }
};

bool fits(double s) { return std::fabs(s - 50) < 4; }

}  // namespace

PluginDesc measureTuningOf(IPlugin& p) {
    auto routes = p.tuningRoutes();
    PluginDesc d = p.desc();
    d.tuning = p.tuning();
    d.bendRange = p.bendRange();
    d.tuningVerified = false;
    if (routes.empty()) { d.tuning = "none"; return d; }
    p.setOffline(true);
    Probe pr{p};
    auto finish = [&](const std::string& route, double range, bool verified) {
        // The caller's plug-in may be one that cannot be doubled by itself.
        if (!p.setTuning(route) && route == "copies") p.setTuning("mono");
        p.setBendRange(range);
        p.setOffline(false);
        p.release();
        d.tuning = route;
        d.bendRange = range;
        d.tuningVerified = verified;
        return d;
    };
    if (!pr.findBase()) return finish(routes[0], d.bendRange, false);

    // Two notes a fifth apart, only the second tuned: the first must stay where
    // it is, and the second must sound at all (many samplers listen to one
    // channel only).
    auto separate = [&] {
        std::vector<float> x;
        int k = pr.key < 72 ? pr.key + 12 : pr.key;
        double f = pr.base * std::pow(2, (k - pr.key) / 12.0), g = f * std::pow(2, 750 / 1200.0);
        if (!render(p, {{1, k, 0, 0}, {2, k + 7, 50, 1}}, pr.blocks + 8, x)) return false;
        size_t from = pr.from + 2 * kBlock, n = std::min(x.size() - from, size_t(0.4 * kRate));
        double stay = level(x, from, n, f), moved = level(x, from, n, f * std::pow(2, 50 / 1200.0));
        double second = level(x, from, n, g), flat = level(x, from, n, f * std::pow(2, 700 / 1200.0));
        return stay > 2 * moved && second > 0.05 * stay && second > 1.5 * flat;
    };
    double oneAtATime = 0;  // the bend range, once a bend is found that moves everything
    for (auto& r : routes) {
        if (r == "none" || r == "copies") continue;
        if (r == "mono" && oneAtATime > 0) continue;
        if (!p.setTuning(r)) continue;
        bool bends = r == "bend" || r == "mono" || r == "mpe";
        double range = r == "mpe" ? kMpeRange : 2;
        p.setBendRange(range);
        double s = pr.shift();
        if (!std::isfinite(s)) continue;
        if (!fits(s) && bends && std::fabs(s) > 1.5) {
            // The plug-in bends by another range than we assumed.
            double guess = range * s / 50;
            range = guess;
            for (double k : {1.0, 2.0, 3.0, 4.0, 5.0, 7.0, 12.0, 24.0, 36.0, 48.0}) if (std::fabs(guess / k - 1) < 0.06) range = k;
            if (range < 0.9 || range > 96) continue;
            p.setBendRange(range);
            s = pr.shift();
        }
        if (!std::isfinite(s) || !fits(s)) continue;
        if (!bends || (r != "mono" && separate())) return finish(r, range, true);
        if (r != "mpe" && !oneAtATime) oneAtATime = range;
    }
    // Exact, but only for one pitch offset at a time: several copies of the
    // plug-in, one for each offset, play what one cannot.
    if (oneAtATime) return finish("copies", oneAtATime, true);
    return finish("none", 2, true);
}

PluginDesc measureTuning(PluginDesc desc, const std::vector<uint8_t>& state) {
    std::string err;
    PluginDesc ask = desc;
    ask.tuning.clear();
    ask.bendRange = 2;
    auto p = createPlugin(ask, true, err);
    if (!p) return desc;
    if (!state.empty()) p->loadState(state.data(), state.size());
    PluginDesc got = measureTuningOf(*p);
    if (!p->alive()) return desc;
    desc.tuning = got.tuning;
    desc.tuningVerified = got.tuningVerified;
    desc.bendRange = got.bendRange;
    return desc;
}

}  // namespace mq::host
