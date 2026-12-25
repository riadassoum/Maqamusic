// The sound card, through miniaudio.
#pragma once
#include <atomic>
#include <functional>
#include <memory>
#include <string>
#include <vector>

namespace mq {

struct DeviceEntry { std::string id, name; bool isDefault; };
struct DeviceType { std::string type; std::vector<DeviceEntry> outputs, inputs; };
struct DeviceRequest {
    std::string type;           // wasapi, dsound, winmm, null ...; empty = best of the system
    std::string output, input;  // id or name; empty output = default device (followed when it changes); "default" also works
    bool wantInput = false;
    int rate = 0, block = 0;    // 0 = choose
    bool exclusive = false;
    // Playback on Windows only:
    double queueMs = -1;        // kept queued at the card; negative = a moderate start, 0 = one period
    bool adaptive = true;       // queue more by itself when the card runs dry
    bool raw = false;           // without Windows' own sound effects, where the driver allows it
    bool classic = false;       // the ordinary shared mode, without a shortened period
};
struct DeviceInfo {
    bool open = false;
    std::string type, name, inputName, path;  // path: low-latency, standard, exclusive, null
    int rate = 0, block = 0, inputChannels = 0;
    int outLatency = 0, inLatency = 0;        // frames
    bool exclusive = false;
    std::string id;                           // of the output, where known
    int minBlock = 0, maxBlock = 0, buffer = 0;
    double afterMs = 0;                       // what the system adds after our queue, by its own account
    bool raw = false, adaptive = false, proAudio = false;
};

class Device {
public:
    using Callback = std::function<void(const float* const* in, int inCh, float* l, float* r, int n)>;
    Device();
    ~Device();
    std::vector<DeviceType> list();
    // Opens without starting: the caller prepares its graph for info().rate first.
    bool open(const DeviceRequest& rq, Callback cb, std::string& err);
    bool start(std::string& err);
    void close();
    const DeviceInfo& info() const { return info_; }
    const DeviceRequest& request() const { return rq_; }
    bool lost() const;                                // stopped without being asked to
    bool takeRerouted() { return rerouted_.exchange(false); }
    uint64_t xruns() const;
    // Playback on Windows: from handing a sound over to its leaving, by the card's own clock. 0 = not known.
    double measuredMs() const;
    double worstWakeMs();                             // longest pause between two callbacks since last asked
    // Housekeeping on the main thread. Tuned: more is queued now, info() is new.
    // Reopen: open() again with request(); moved says whether the default device changed.
    enum class Poll { Nothing, Tuned, Reopen };
    Poll poll(bool& moved);
    struct Impl;

private:
    void describe();
    std::unique_ptr<Impl> p_;
    DeviceInfo info_;
    DeviceRequest rq_;
    std::atomic<bool> lost_{false}, rerouted_{false}, closing_{false};
    std::atomic<uint64_t> xruns_{0};
    friend struct Impl;
};

}  // namespace mq
