// Small building blocks shared by the core, the DSP and the tests.
#pragma once
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>
#if defined(__SSE2__)
#include <emmintrin.h>
#include <xmmintrin.h>
#endif

namespace mq {

constexpr double kPi = 3.14159265358979323846;
constexpr float kSilenceDb = -150.0f;

inline double dbToGain(double db) { return db <= kSilenceDb ? 0.0 : std::pow(10.0, db / 20.0); }
inline double gainToDb(double g) { return g <= 3.1622776601683795e-8 ? (double)kSilenceDb : 20.0 * std::log10(g); }
inline double centsToRatio(double c) { return std::exp2(c / 1200.0); }
inline double keyToHz(double key, double cents = 0) { return 440.0 * std::exp2((key - 69.0) / 12.0 + cents / 1200.0); }
template <class T> inline T clamp(T v, T lo, T hi) { return v < lo ? lo : (v > hi ? hi : v); }
inline bool finite(double v) { return std::isfinite(v); }

// Denormals make decaying reverbs and filters up to a hundred times slower.
class DenormalGuard {
public:
    DenormalGuard() {
#if defined(__SSE2__)
        old_ = _mm_getcsr();
        _mm_setcsr(old_ | 0x8040);
#endif
    }
    ~DenormalGuard() {
#if defined(__SSE2__)
        _mm_setcsr(old_);
#endif
    }
private:
    unsigned old_ = 0;
};

// True on a thread while it runs the audio callback; the tests' allocation
// detector looks at it.
extern thread_local bool tInAudio;
struct AudioScope {
    bool prev;
    AudioScope() : prev(tInAudio) { tInAudio = true; }
    ~AudioScope() { tInAudio = prev; }
};

// Single producer, single consumer. Capacity is a power of two.
template <class T> class Spsc {
public:
    explicit Spsc(size_t capacity) {
        size_t n = 1;
        while (n < capacity) n <<= 1;
        buf_.resize(n);
        mask_ = n - 1;
    }
    bool push(const T& v) {
        size_t h = head_.load(std::memory_order_relaxed);
        if (h - tail_.load(std::memory_order_acquire) > mask_) return false;
        buf_[h & mask_] = v;
        head_.store(h + 1, std::memory_order_release);
        return true;
    }
    bool pop(T& v) {
        size_t t = tail_.load(std::memory_order_relaxed);
        if (t == head_.load(std::memory_order_acquire)) return false;
        v = buf_[t & mask_];
        tail_.store(t + 1, std::memory_order_release);
        return true;
    }
    bool empty() const { return tail_.load(std::memory_order_acquire) == head_.load(std::memory_order_acquire); }
private:
    std::vector<T> buf_;
    size_t mask_;
    alignas(64) std::atomic<size_t> head_{0};
    alignas(64) std::atomic<size_t> tail_{0};
};

// Linear ramp to a target over a fixed time; lands exactly on the target.
class Ramp {
public:
    void setTime(double sampleRate, double ms) { len_ = std::max(1, (int)(sampleRate * ms / 1000.0)); }
    void snap(float v) { cur_ = target_ = v; left_ = 0; }
    void set(float v) {
        if (v == target_) return;
        target_ = v;
        left_ = len_;
        step_ = (target_ - cur_) / (float)left_;
    }
    inline float next() {
        if (left_ > 0) {
            if (--left_ == 0) cur_ = target_;
            else cur_ += step_;
        }
        return cur_;
    }
    void skip(int n) {
        if (left_ <= n) { cur_ = target_; left_ = 0; }
        else { cur_ += step_ * (float)n; left_ -= n; }
    }
    float value() const { return cur_; }
    float target() const { return target_; }
    bool moving() const { return left_ > 0; }
private:
    float cur_ = 0, target_ = 0, step_ = 0;
    int left_ = 0, len_ = 256;
};

// Ring buffer that delays by a whole number of samples. A change of delay is
// cross-faded, so editing during playback never clicks.
class DelayLine {
public:
    void prepare(int maxDelay, int maxBlock) {
        size_t n = 1;
        while (n < (size_t)(maxDelay + maxBlock + 4)) n <<= 1;
        for (auto& b : buf_) b.assign(n, 0.0f);
        mask_ = n - 1;
        max_ = maxDelay;
        pos_ = 0;
        cur_ = -1;
    }
    int maxDelay() const { return max_; }
    void clear() { for (auto& b : buf_) std::fill(b.begin(), b.end(), 0.0f); cur_ = -1; }
    // out may be the same as in.
    void process(const float* inL, const float* inR, float* outL, float* outR, int n, int delay) {
        delay = clamp(delay, 0, max_);
        if (cur_ < 0) cur_ = delay;
        for (int i = 0; i < n; ++i) {
            buf_[0][(pos_ + i) & mask_] = inL[i];
            buf_[1][(pos_ + i) & mask_] = inR[i];
        }
        if (cur_ == delay) {
            for (int i = 0; i < n; ++i) {
                size_t r = (pos_ + i - (size_t)delay) & mask_;
                outL[i] = buf_[0][r];
                outR[i] = buf_[1][r];
            }
        } else {
            for (int i = 0; i < n; ++i) {
                float x = (float)(i + 1) / (float)n;
                size_t a = (pos_ + i - (size_t)cur_) & mask_, b = (pos_ + i - (size_t)delay) & mask_;
                outL[i] = buf_[0][a] + (buf_[0][b] - buf_[0][a]) * x;
                outR[i] = buf_[1][a] + (buf_[1][b] - buf_[1][a]) * x;
            }
            cur_ = delay;
        }
        pos_ += n;
    }
private:
    std::vector<float> buf_[2];
    size_t mask_ = 0, pos_ = 0;
    int max_ = 0, cur_ = -1;
};

// Small deterministic noise source.
struct Rng {
    uint32_t s = 0x9E3779B9u;
    inline uint32_t next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
    inline float bipolar() { return (float)(int32_t)next() * 4.6566128730773926e-10f; }
    inline float unipolar() { return (float)(next() >> 8) * 5.9604644775390625e-8f; }
};

}  // namespace mq
