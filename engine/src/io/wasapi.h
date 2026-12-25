// Our own way to the Windows sound card, for playback only. miniaudio cannot
// say how many frames are queued, cannot keep a chosen number queued and does
// not notice when the card ran dry; all three are needed to run at the
// smallest delay a machine can bear.
#pragma once
#ifdef _WIN32
#include <atomic>
#include <functional>
#include <memory>
#include <string>

namespace mq {

struct WasapiRequest {
    std::string output;      // endpoint id; empty = the default, followed when it changes
    int period = 0;          // frames; 0 = the smallest the driver offers
    double queueMs = 0;      // keep at least this much queued; 0 = one period
    bool raw = false;        // ask Windows to leave its sound effects out
    bool classic = false;    // leave IAudioClient3 alone (safest)
    bool adaptive = true;
};
struct WasapiInfo {
    std::string id, name, path;    // low-latency or standard
    int rate = 0, period = 0, minPeriod = 0, maxPeriod = 0, defaultPeriod = 0, buffer = 0, channels = 0;
    double streamLatencyMs = 0;    // what Windows adds after our queue, by its own account
    bool raw = false;
};

class WasapiOut {
public:
    using Pull = std::function<void(float* l, float* r, int n)>;
    WasapiOut();
    ~WasapiOut();
    bool open(const WasapiRequest& rq, Pull pull, std::string& err);   // does not start
    bool start(std::string& err);
    void close();
    const WasapiInfo& info() const { return info_; }
    int queue() const { return queue_.load(); }         // frames kept queued now
    uint64_t glitches() const { return glitches_.load(); }
    double measuredMs() const { return measured_.load(); }   // from handing over to leaving, by the card's own clock; 0 = unknown
    double worstWakeMs() { return worst_.exchange(0); }
    bool grew() { return grew_.exchange(false); }
    bool lost() const { return lost_.load(); }
    bool proAudio() const { return pro_.load(); }        // the thread runs in Windows' "Pro Audio" class
    bool moved();                                       // another device became the default
    struct Impl;
private:
    std::unique_ptr<Impl> p_;
    WasapiInfo info_;
    std::atomic<int> queue_{0};
    std::atomic<uint64_t> glitches_{0};
    std::atomic<double> measured_{0}, worst_{0};
    std::atomic<bool> grew_{false}, lost_{false}, pro_{false};
    friend struct Impl;
};

}  // namespace mq
#endif
