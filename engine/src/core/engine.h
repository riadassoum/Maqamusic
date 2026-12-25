// The main-thread side: the project as the client sent it, the plug-in
// instances, the device, and the compiler that turns all of it into
// Snapshots. Everything here runs on the main thread unless noted.
#pragma once
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>
#include "graph.h"
#include "stretch.h"
#include "io/device.h"
#include "json.hpp"

namespace mq {

using json = nlohmann::json;

// Thrown by command handlers; becomes {"ok":false,"e":...,"code":...}.
struct ApiError {
    std::string code, text;
};

// Lenient readers: a wrong type or a missing key gives the default.
double jnum(const json& j, const char* key, double def);
bool jbool(const json& j, const char* key, bool def);
std::string jstr(const json& j, const char* key, const std::string& def = "");
const json& jget(const json& j, const char* key);  // null when missing
std::string b64encode(const std::vector<uint8_t>& d);
bool b64decode(const std::string& s, std::vector<uint8_t>& d);

json descToJson(const PluginDesc& d);
PluginDesc descFromJson(const json& j);

struct MidiNoteDef { double p, len; float key, vel; };   // key in semitones, cents included
struct MidiCcDef { double p; int cc; float value; };
struct ClipDef {
    bool audio = false, mute = false, loop = false, reverse = false;
    double pos = 0, len = 0, offset = 0, loopLen = 0;
    double transpose = 0, rate = 1, gain = 0, fadeIn = 0, fadeOut = 0;
    std::vector<MidiNoteDef> notes;
    std::vector<MidiCcDef> ccs;
    std::string file, id;
    double stretch = 1, pitch = 0;         // length factor, cents
    std::shared_ptr<Stretcher::Item> twin; // the stretched copy, when one is needed
    bool told = true;                      // the client knows how the copy went
    double pitchRatio() const { return centsToRatio(pitch); }
};
struct LaneDef { std::string target; struct Pt { double beat, value; uint8_t shape; }; std::vector<Pt> pts; };
struct SendDef { std::string to; double level = 0; bool pre = false, sidechain = false; };
struct FxEntry {
    std::string id, track;
    std::shared_ptr<FxRt> rt;
    std::shared_ptr<DelayLine> dry;
    std::vector<ParamInfo> params;
    std::unordered_map<std::string, uint32_t> byId;
    int latency = 0;
    bool crashed = false, editorOpen = false;
    std::unordered_map<uint32_t, int64_t> lastSent;      // fx.changed throttle
    std::unordered_map<uint32_t, double> pending;
};
struct TrackDef {
    std::string id, name, kind = "track", output = "master", inputKind = "midi";
    double vol = 0, pan = 0, width = 1;
    bool mute = false, solo = false, arm = false, monitor = false;
    int inputChannel = 0;
    std::vector<SendDef> sends;
    std::vector<ClipDef> clips;
    std::vector<LaneDef> lanes;
    std::vector<std::shared_ptr<FxEntry>> fx;
    std::shared_ptr<TrackRt> rt;
    std::shared_ptr<const TrackSeq> seq;                 // compiled; null = to do
    std::shared_ptr<const std::vector<Lane>> clanes;
    std::vector<std::string> warnings;
    uint64_t routed = 0;                                 // when its routing last changed: the later change loses a circle
};

// Makes plug-ins of format "test"; set by the tests only.
extern std::unique_ptr<IPlugin> (*gTestPlugin)(const PluginDesc&);

class Streamer;
class Recorder;
class RenderJob;
struct HostGlue;
class LiveBoard;

class Engine {
public:
    using Emit = std::function<void(const json&)>;       // any thread
    explicit Engine(Emit emit, int workers = -1);
    ~Engine();

    json call(const std::string& method, const json& p); // throws ApiError
    bool wantsQuit() const { return quit_; }
    void idle();                                         // housekeeping, about every 10 ms
    void flush();                                        // compile now if something changed

    // RPC thread: returns true when the message was handled without the main thread.
    bool fastLive(const std::string& method, const json& p);
    void forwardedLive() { ++liveQueued_; }              // a live message had to go through the main queue
    void liveDone() { --liveQueued_; }                   // ... and has been carried out

    // --- for tests, which drive the graph without a device ---
    Processor& processor() { return *proc_; }
    // inputs > 0 also stands in for a recording device; latencies in frames.
    void useVirtualDevice(int rate, bool readFilesAtOnce = true, int inputs = 0, int outLatency = 0, int inLatency = 0);
    double sampleRate() const { return rate_; }

private:
    friend class RenderJob;
    using Handler = json (Engine::*)(const json&);
    static const std::unordered_map<std::string, Handler>& table();

    json hello(const json&); json quit(const json&);
    json deviceList(const json&); json deviceOpen(const json&); json deviceClose(const json&); json deviceStatus(const json&);
    json pluginScan(const json&); json pluginBuiltins(const json&); json pluginScanCancel(const json&);
    json projectReset(const json&); json projectSet(const json&);
    json trackPut(const json&); json trackRemove(const json&); json trackOrder(const json&); json trackLevel(const json&);
    json fxAdd(const json&); json fxRemove(const json&); json fxMove(const json&); json fxBypass(const json&);
    json fxParams(const json&); json fxParam(const json&); json fxTuning(const json&); json fxPresets(const json&); json fxPreset(const json&);
    json fxState(const json&); json fxFile(const json&); json fxEditor(const json&); json fxMeter(const json&);
    json play(const json&); json stop(const json&); json pause(const json&); json locate(const json&); json record(const json&); json status(const json&);
    json liveNote(const json&); json liveBend(const json&); json liveCc(const json&); json livePanic(const json&); json liveBoard(const json&);
    json meterGet(const json&); json meterReset(const json&);
    json renderStart(const json&); json renderCancel(const json&);
    json fileInfo(const json&); json filePeaks(const json&); json fileAnalyse(const json&);

    TrackDef& track(const json& p, const char* key = "track");
    std::shared_ptr<FxEntry> fx(const json& p);
    uint32_t paramIndex(FxEntry& e, const json& p);
    void parseTrack(TrackDef& t, const json& j);
    void applyLevels(TrackDef& t);
    void updateAudible();
    void ensureMaster();
    std::shared_ptr<const TrackSeq> compileSeq(TrackDef& t, double rate);
    std::shared_ptr<const std::vector<Lane>> compileLanes(TrackDef& t, double rate);
    struct Edge { int from, to; const SendDef* send; };
    std::vector<Edge> routes(std::vector<std::string>* warn, const std::string& only);
    std::shared_ptr<Snapshot> compile(double rate, bool render);
    std::shared_ptr<AudioSource> source(const std::string& file, std::string& err);
    void touch() { dirty_ = true; }
    void refreshFx(FxEntry& e, bool params);
    void setRate(int rate, int outLat, int inLat);
    bool prepareAll(double rate, std::string& err);
    double beatOf(int64_t frame) const;
    int64_t frameOf(double beat) const;
    void sendCommand(Command c);
    void startTransport(const json& p, bool record);
    void emitState();
    void checkDevice();
    bool openDevice(const DeviceRequest& rq, std::string& err);   // opens, prepares everything for its rate, starts
    json paramJson(FxEntry& e, uint32_t index, double v);
    void pollPlugins();
    void readRecorded();
    void finishRender();
    void requireIdle() const;
    void checkStretched();

    Emit emit_;
    std::unique_ptr<Processor> proc_;
    std::unique_ptr<LiveBoard> board_;                    // outlives the device, whose callback plays it
    std::unique_ptr<Device> dev_;
    std::unique_ptr<Streamer> stream_;
    std::unique_ptr<Recorder> rec_;
    std::unique_ptr<RenderJob> render_;
    std::unique_ptr<HostGlue> glue_;
    double rate_ = 48000;
    bool quit_ = false, dirty_ = true;
    int64_t dirtySince_ = 0;

    std::vector<TempoPoint> tempoDef_;
    std::vector<MeterPoint> meterDef_;
    TempoMap tempo_;
    uint64_t tempoGen_ = 1, seqGen_ = 1, routeGen_ = 0;
    bool loopOn_ = false;
    double loopStart_ = 0, loopEnd_ = 0, a4_ = 440;
    Metronome metro_;
    std::vector<std::unique_ptr<TrackDef>> tracks_;
    std::unordered_map<std::string, std::shared_ptr<FxEntry>> fx_;
    std::unordered_map<std::string, std::shared_ptr<SendRt>> edges_;
    std::unordered_map<std::string, std::weak_ptr<AudioSource>> sources_;
    std::unique_ptr<Stretcher> stretcher_;
    uint32_t nextUid_ = 1;
    int nextJob_ = 1;
    int shownState_ = -1;
    double stopBeat_ = 0;
    bool virtual_ = false;
    int virtualInputs_ = 0;
    bool running() const { return virtual_ || dev_->info().open; }
    int64_t retryAt_ = 0;
    int retries_ = 0;
    bool reopen_ = false;

    std::mutex liveMutex_;
    std::unordered_map<std::string, uint32_t> liveTracks_;  // tracks the audio thread already knows
    std::atomic<int> liveQueued_{0};
    std::atomic<bool> rendering_{false};
    std::atomic<double> tune_{0};                        // concert pitch as semitones from A 440
};

}  // namespace mq
