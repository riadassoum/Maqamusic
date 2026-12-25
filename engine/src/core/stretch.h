// Longer or shorter without a change of pitch. The work is done once, in the
// background, into a temporary file that then plays like any other clip: no
// delay in the audio path, no load on the audio thread, and a render that is
// the same as playback. A change of pitch is a stretch by the same ratio,
// undone by the clip's own resampling.
#pragma once
#include <atomic>
#include <condition_variable>
#include <deque>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include "io/audiofile.h"

namespace mq {

// Writes `in` made `factor` times as long to `out` (32-bit float wav). Sample
// p of the source lands at p * factor. False with a reason, or when cancelled.
bool stretchFile(const std::string& in, const std::string& out, double factor, const std::atomic<bool>& cancel, std::string& err);

class Stretcher {
public:
    ~Stretcher();
    enum State { Working, Ready, Failed };
    struct Item {
        std::string key, in, file, err;
        double factor = 1;
        std::atomic<int> state{Working};
        std::atomic<bool> cancel{false};
        ~Item() { if (!file.empty()) removeUtf8(file); }
    };
    // The stretched twin of a file; the work starts at the first request.
    // Work nobody has begun yet is skipped once nobody holds the item, and the
    // file is deleted with the last holder.
    std::shared_ptr<Item> get(const std::string& file, double factor);
    // Main thread: true when something was finished since the last call.
    bool finished() { return done_.exchange(false); }
    void wait(const Item& i);

private:
    void run();
    std::mutex m_;
    std::condition_variable cv_, ready_;
    std::unordered_map<std::string, std::weak_ptr<Item>> items_;
    std::deque<std::weak_ptr<Item>> todo_;
    std::atomic<bool> done_{false};
    bool quit_ = false;
    int count_ = 0;
    std::shared_ptr<Item> now_;
    std::thread th_;
};

}  // namespace mq
