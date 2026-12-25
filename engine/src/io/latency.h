// Knows when the sound card ran dry, and how much to keep queued because of
// it. Plain arithmetic without any system call, so that it is tested as it is.
#pragma once
#include <algorithm>
#include <cstdint>
#include <deque>

namespace mq {

// The card swallows frames at a steady rate as long as it is fed. When it runs
// dry it plays silence and falls behind for good, so the smallest distance
// between "should have been taken" and "was taken" jumps and stays up. A
// thread that merely woke late does not move that smallest distance, which is
// why this is counted instead of late wake-ups. Two more conditions keep a
// driver that reports in jumps from looking like a gap: nothing was left in the
// queue at some point, and the distance is still there a tenth of a second later.
class GlitchMeter {
public:
    void start(double rate, int period) { *this = GlitchMeter(); rate_ = rate; period_ = period; }
    // seconds: any steady clock. taken: frames the card has taken since start().
    // left: frames still queued. Returns how many new gaps became certain.
    int add(double seconds, int64_t taken, int64_t left) {
        if (t0_ < 0) { t0_ = seconds; taken0_ = taken; end_ = kWindow; }
        const double t = seconds - t0_, lag = t * rate_ - (double)(taken - taken0_);
        int found = 0;
        if (t >= end_) {
            if (low_ < 1e299) {
                const bool jumped = low_ - base_ > std::max(0.6 * period_, 0.0008 * rate_);
                if (settle_ > 0) { --settle_; base_ = low_; }    // the first moments after opening are not judged
                else if (jumped && suspect_) { found = 1; ++count_; suspect_ = false; base_ = low_; }
                else if (jumped && (empty_ || wasEmpty_)) suspect_ = true;
                else { suspect_ = false; base_ = low_; }         // follows the drift between the two clocks
            }
            wasEmpty_ = empty_;
            empty_ = false;
            low_ = 1e300;
            end_ = t + kWindow;
        }
        if (left <= 0) empty_ = true;
        low_ = std::min(low_, lag);
        return found;
    }
    int64_t count() const { return count_; }
private:
    static constexpr double kWindow = 0.1;
    double rate_ = 48000, t0_ = -1, low_ = 1e300, base_ = 1e300, end_ = 0;
    int64_t taken0_ = 0, count_ = 0;
    int period_ = 480, settle_ = 5;
    bool empty_ = false, wasEmpty_ = false, suspect_ = false;
};

// One lone gap can be a virus scanner; two within ten seconds are a queue that
// is too short for this machine. Then it grows by a step and is judged anew.
class QueueTuner {
public:
    void start(int rate, int period, int queue, bool adaptive) {
        rate_ = rate; period_ = std::max(1, period); queue_ = queue; adaptive_ = adaptive; recent_.clear();
    }
    int queue() const { return queue_; }
    // True when the queue grew.
    bool glitch(double seconds) {
        if (!adaptive_) return false;
        recent_.push_back(seconds);
        while (!recent_.empty() && seconds - recent_.front() > 10) recent_.pop_front();
        if (recent_.size() < 2 || queue_ >= limit()) return false;
        recent_.clear();
        int step = std::max(1, (int)(0.0025 * rate_ + period_ - 1) / period_) * period_;
        // Already long and still failing: small steps would drag the crackling out.
        if (queue_ > rate_ / 50) step = std::max(step, (queue_ / 2 + period_ - 1) / period_ * period_);
        queue_ = std::min(queue_ + step, limit());
        return true;
    }
    int limit() const { return std::max((rate_ / 10 + period_ - 1) / period_ * period_, period_); }   // 100 ms
    // What to begin with: at least `ms`, in whole periods.
    static int beginWith(int rate, int period, double ms) {
        int p = std::max(1, period), want = (int)(ms * rate / 1000 + 0.5);
        return std::max(p, (want + p - 1) / p * p);
    }
private:
    int rate_ = 48000, period_ = 480, queue_ = 480;
    bool adaptive_ = true;
    std::deque<double> recent_;
};

}  // namespace mq
