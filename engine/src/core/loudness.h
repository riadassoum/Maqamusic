// ITU-R BS.1770-5 loudness and true peak.
#pragma once
#include <atomic>
#include <cstdint>
#include <vector>

namespace mq {

// Four times oversampled peak detector.
class TruePeak {
public:
    static constexpr int kTaps = 24;
    TruePeak();
    void reset();
    // Highest inter-sample magnitude around x (delayed by kTaps/2 samples).
    inline float push(float x) {
        pos_ = (pos_ + kTaps - 1) % kTaps;
        h_[pos_] = h_[pos_ + kTaps] = x;
        const float* s = h_ + pos_;
        float m = 0;
        for (int p = 0; p < 4; ++p) {
            const float* c = c_[p];
            float y = 0;
            for (int k = 0; k < kTaps; ++k) y += c[k] * s[k];
            y = y < 0 ? -y : y;
            if (y > m) m = y;
        }
        return m;
    }
private:
    typedef float Row[kTaps];
    static const Row* table();
    const Row* c_;
    float h_[2 * kTaps];
    int pos_ = 0;
};

class LoudnessMeter {
public:
    void prepare(double sampleRate);
    void reset();             // same thread as process
    void process(const float* l, const float* r, int n);
    double momentary() const { return m_.load(std::memory_order_relaxed); }
    double shortTerm() const { return s_.load(std::memory_order_relaxed); }
    double integrated() const { return i_.load(std::memory_order_relaxed); }
    double truePeakDb() const { return tp_.load(std::memory_order_relaxed); }

private:
    struct Biquad { double b0 = 1, b1 = 0, b2 = 0, a1 = 0, a2 = 0, z1 = 0, z2 = 0;
        inline double run(double x) { double y = b0 * x + z1; z1 = b1 * x - a1 * y + z2; z2 = b2 * x - a2 * y; return y; } };
    Biquad pre_[2], rlb_[2];
    TruePeak peak_[2];
    void step();
    int hop_ = 4800, fill_ = 0;
    double acc_ = 0;
    double ring_[30] = {0};   // 100 ms energies, three seconds
    int ringPos_ = 0, ringCount_ = 0;
    // Gating blocks are kept as a histogram of 0.05 LU steps from -70 to +30
    // LUFS, so a session of any length needs constant memory and time.
    static constexpr int kBins = 2000;
    std::vector<uint32_t> hist_;
    std::vector<double> energy_;  // exact energy per bin
    float peakMax_ = 0;
    std::atomic<double> m_{-150}, s_{-150}, i_{-150}, tp_{-150};
};

}  // namespace mq
