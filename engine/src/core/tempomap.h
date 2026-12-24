// Beats (quarter notes) <-> seconds <-> bars. Immutable once built.
#pragma once
#include <cstdint>
#include <vector>

namespace mq {

struct TempoPoint { double beat, bpm; };
struct MeterPoint { double beat; int num, den; };

class TempoMap {
public:
    TempoMap() { set({}, {}); }
    void set(std::vector<TempoPoint> tempo, std::vector<MeterPoint> meter);
    double beatToSeconds(double beat) const;
    double secondsToBeat(double sec) const;
    double bpmAt(double beat) const;
    int64_t beatToFrame(double beat, double sr) const;
    double frameToBeat(int64_t frame, double sr) const { return secondsToBeat((double)frame / sr); }

    struct Bar { int64_t bar; double beatInBar, start, length; int num, den; };  // bar counts from 0; before beat 0 it is negative
    Bar barAt(double beat) const;
    double barToBeat(int64_t bar) const;
    const std::vector<TempoPoint>& tempo() const { return tempo_; }
    const std::vector<MeterPoint>& meter() const { return meter_; }

private:
    std::vector<TempoPoint> tempo_;
    std::vector<double> sec_;       // time of each tempo point
    std::vector<MeterPoint> meter_;
    std::vector<int64_t> bar_;      // bar number of each meter point
    size_t tempoIndex(double beat) const;
    size_t meterIndex(double beat) const;
};

}  // namespace mq
