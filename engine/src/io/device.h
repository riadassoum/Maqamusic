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
};
struct DeviceInfo {
    bool open = false;
    std::string type, name, inputName, path;  // path: low-latency, standard, exclusive, null
    int rate = 0, block = 0, inputChannels = 0;
    int outLatency = 0, inLatency = 0;        // frames
    bool exclusive = false;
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
    bool lost() const { return lost_.load(); }        // stopped without being asked to
    bool takeRerouted() { return rerouted_.exchange(false); }
    uint64_t xruns() const { return xruns_.load(); }
    struct Impl;

private:
    std::unique_ptr<Impl> p_;
    DeviceInfo info_;
    DeviceRequest rq_;
    std::atomic<bool> lost_{false}, rerouted_{false}, closing_{false};
    std::atomic<uint64_t> xruns_{0};
    friend struct Impl;
};

}  // namespace mq
