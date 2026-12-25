// Background loading of the audio pages that playback is about to need.
#pragma once
#include <condition_variable>
#include <mutex>
#include <thread>
#include "graph.h"

namespace mq {

class Streamer {
public:
    explicit Streamer(Processor& p);
    ~Streamer();
    struct Plan { std::vector<std::shared_ptr<const TrackSeq>> seqs; double rate = 48000; bool loop = false; int64_t loopStart = 0, loopEnd = 0; };
    void setPlan(Plan p);
    // Loads what [pos, pos + seconds) needs before returning.
    void prime(int64_t pos, double seconds);
    static constexpr int64_t kBudget = 384ll << 20;

private:
    template <class F> static void pages(const AudioClipRt& c, int64_t a, int64_t b, F f);
    void run();
    Processor& proc_;
    std::mutex m_;
    std::condition_variable cv_;
    std::shared_ptr<const Plan> plan_;
    bool quit_ = false;
    std::atomic<int64_t> hint_{INT64_MIN};   // where playback is about to start
    std::atomic<int> hintLeft_{0};
    uint64_t tick_ = 1;
    std::vector<std::pair<float*, uint64_t>> grave_;
    std::thread th_;
};

}  // namespace mq
