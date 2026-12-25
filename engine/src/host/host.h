// What the engine needs from the host layer besides createPlugin(). Main thread
// only unless a comment says otherwise.
#pragma once
#include <functional>
#include <memory>
#include <string>
#include <utility>
#include <vector>
#include "host/plugin.h"

namespace mq::host {

// Runs "--bridge ..." and "--probe ..." and returns the exit code; -1 means the
// command line is not ours. Must be the first call in main().
int subcommand(int argc, char** argv);

void init();
// Every 10 ms or so: window messages, plug-in timers and callbacks, bridge health.
void idle();
// Sleeps until a window message, wakeEvent (a Windows event handle, may be null)
// or the timeout.
void waitMain(int ms, void* wakeEvent = nullptr);

// false (default): bridged plug-ins add no latency, the audio thread waits for
// them for a bounded part of a block. true: one buffered block, reported in
// latency(), and no wait at all. Applies to plug-ins prepared afterwards.
void setBridgeBuffered(bool on);
// Where the engines for bridging live. Default: next to our own executable.
void setBridgeExecutable(int bits, const std::string& path);

// Memory that must stay free when an instrument is loaded a second time for
// exact chords (the "copies" route). Default 1 GB.
void setCopyReserve(uint64_t bytes);

std::vector<std::string> defaultFolders();

class Scanner {
public:
    struct Progress { std::string path; int done = 0, total = 0; };
    struct Failure { std::string path, reason; };
    std::function<void(const Progress&)> onProgress;
    std::function<void(const std::vector<PluginDesc>&, const std::vector<Failure>&)> onDone;
    int timeoutMs = 45000;  // per file

    virtual ~Scanner() = default;
    // Empty paths: defaultFolders(). A path may be a folder, a plug-in file or a
    // VST3 bundle. rescan ignores the cache. False when already running.
    virtual bool start(std::vector<std::string> paths, bool rescan, const std::string& cacheFile) = 0;
    virtual void cancel() = 0;
    virtual bool running() const = 0;
    virtual void poll() = 0;  // delivers the callbacks
    static std::unique_ptr<Scanner> create();
};

// Loads one file in this process and lists what is in it. The scanner runs this
// in a child process; tests call it directly.
bool probeFile(const std::string& path, std::vector<PluginDesc>& out, std::string& err);


// Loads a throw-away copy, plays test notes off-line and finds the route that
// gives exact quarter tones, with the given settings if there are any (a sound
// may set its own bend range). Returns desc with tuning, tuningVerified and
// bendRange filled in. A sound that cannot be measured (silent, percussive,
// noisy) keeps the best guess, unverified.
PluginDesc measureTuning(PluginDesc desc, const std::vector<uint8_t>& state = {});
// The same on a plug-in the caller owns; it is prepared and reset many times and
// left released, with the route found in force.
PluginDesc measureTuningOf(IPlugin& p);

}  // namespace mq::host
