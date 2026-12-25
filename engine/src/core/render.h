// Rendering to files, faster than real time, on its own thread.
#pragma once
#include <functional>
#include <thread>
#include "graph.h"

namespace mq {

class RenderJob {
public:
    struct Out { std::string track, file; int node = -1; };  // empty track = the mix
    struct Setup {
        int job = 0;
        std::shared_ptr<const Snapshot> snap;
        std::vector<Out> outs;
        bool prefader = false;
        FileFormat format = FileFormat::Wav24;
        int64_t from = 0, to = 0;
        double tail = -1;                   // seconds; negative = until silence, at most 30 s
        enum Norm { None, Peak, Lufs } norm = None;
        double target = -14, ceiling = -1;
        bool dither = true;
        int workers = 0;
        std::vector<std::shared_ptr<IPlugin>> plugins;
        double oldRate = 0;
    };
    struct Result {
        bool ok = false, cancelled = false, limited = false;
        std::string error;
        double lufs = -150, truePeak = -150, seconds = 0, gain = 0, took = 0;
    };
    explicit RenderJob(Setup s);
    ~RenderJob();
    void cancel() { cancel_ = true; }
    bool finished() const { return done_.load(); }
    double progress() const { return progress_.load(); }
    int64_t lastBeat() const { return beat_.load(); }        // nowNs() of the last finished block
    const Setup& setup() const { return s_; }
    const Result& result() const { return r_; }              // after finished()
    double shown = -1;
    bool stalled = false;

private:
    void run();
    Setup s_;
    Result r_;
    std::unique_ptr<Processor> proc_;
    std::atomic<bool> cancel_{false}, done_{false};
    std::atomic<double> progress_{0};
    std::atomic<int64_t> beat_{0};
    std::thread th_;
};

}  // namespace mq
