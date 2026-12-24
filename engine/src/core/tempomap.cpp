#include "tempomap.h"
#include <algorithm>
#include <cmath>

namespace mq {

void TempoMap::set(std::vector<TempoPoint> t, std::vector<MeterPoint> m) {
    t.erase(std::remove_if(t.begin(), t.end(), [](const TempoPoint& p) { return !std::isfinite(p.beat) || !std::isfinite(p.bpm); }), t.end());
    for (auto& p : t) { p.beat = std::max(0.0, p.beat); p.bpm = std::min(2000.0, std::max(1.0, p.bpm)); }
    std::stable_sort(t.begin(), t.end(), [](const TempoPoint& a, const TempoPoint& b) { return a.beat < b.beat; });
    tempo_.clear();
    for (auto& p : t) {
        if (!tempo_.empty() && tempo_.back().beat == p.beat) tempo_.back() = p;
        else tempo_.push_back(p);
    }
    if (tempo_.empty()) tempo_.push_back({0, 120});
    // The first tempo also rules everything before it, the count-in included.
    tempo_[0].beat = 0;
    sec_.assign(tempo_.size(), 0.0);
    for (size_t i = 1; i < tempo_.size(); ++i)
        sec_[i] = sec_[i - 1] + (tempo_[i].beat - tempo_[i - 1].beat) * 60.0 / tempo_[i - 1].bpm;

    m.erase(std::remove_if(m.begin(), m.end(), [](const MeterPoint& p) { return !std::isfinite(p.beat) || p.num < 1 || p.den < 1; }), m.end());
    for (auto& p : m) { p.beat = std::max(0.0, p.beat); p.num = std::min(p.num, 128); p.den = std::min(p.den, 64); }
    std::stable_sort(m.begin(), m.end(), [](const MeterPoint& a, const MeterPoint& b) { return a.beat < b.beat; });
    meter_.clear();
    for (auto& p : m) {
        if (!meter_.empty() && meter_.back().beat == p.beat) meter_.back() = p;
        else meter_.push_back(p);
    }
    if (meter_.empty()) meter_.push_back({0, 4, 4});
    meter_[0].beat = 0;
    bar_.assign(meter_.size(), 0);
    for (size_t i = 1; i < meter_.size(); ++i) {
        double len = meter_[i - 1].num * 4.0 / meter_[i - 1].den;
        // A change inside a bar cuts that bar short; the next one starts here.
        bar_[i] = bar_[i - 1] + (int64_t)std::ceil((meter_[i].beat - meter_[i - 1].beat) / len - 1e-9);
    }
}

size_t TempoMap::tempoIndex(double beat) const {
    auto it = std::upper_bound(tempo_.begin(), tempo_.end(), beat, [](double b, const TempoPoint& p) { return b < p.beat; });
    return it == tempo_.begin() ? 0 : (size_t)(it - tempo_.begin()) - 1;
}
size_t TempoMap::meterIndex(double beat) const {
    auto it = std::upper_bound(meter_.begin(), meter_.end(), beat + 1e-9, [](double b, const MeterPoint& p) { return b < p.beat; });
    return it == meter_.begin() ? 0 : (size_t)(it - meter_.begin()) - 1;
}
double TempoMap::beatToSeconds(double beat) const {
    size_t i = tempoIndex(beat);
    return sec_[i] + (beat - tempo_[i].beat) * 60.0 / tempo_[i].bpm;
}
double TempoMap::secondsToBeat(double s) const {
    auto it = std::upper_bound(sec_.begin(), sec_.end(), s);
    size_t i = it == sec_.begin() ? 0 : (size_t)(it - sec_.begin()) - 1;
    return tempo_[i].beat + (s - sec_[i]) * tempo_[i].bpm / 60.0;
}
double TempoMap::bpmAt(double beat) const { return tempo_[tempoIndex(beat)].bpm; }
int64_t TempoMap::beatToFrame(double beat, double sr) const { return (int64_t)std::llround(beatToSeconds(beat) * sr); }

TempoMap::Bar TempoMap::barAt(double beat) const {
    size_t i = meterIndex(beat);
    const auto& m = meter_[i];
    double len = m.num * 4.0 / m.den;
    int64_t k = (int64_t)std::floor((beat - m.beat) / len + 1e-9);
    double start = m.beat + (double)k * len;
    return {bar_[i] + k, std::max(0.0, beat - start), start, len, m.num, m.den};
}
double TempoMap::barToBeat(int64_t bar) const {
    size_t i = 0;
    while (i + 1 < bar_.size() && bar_[i + 1] <= bar) ++i;
    return meter_[i].beat + (double)(bar - bar_[i]) * meter_[i].num * 4.0 / meter_[i].den;
}

}  // namespace mq
