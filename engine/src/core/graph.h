// The audio side: an immutable Snapshot built by the main thread and the
// Processor that plays it. See "Threads in the engine" in ARCHITECTURE.md.
#pragma once
#include <atomic>
#include <memory>
#include <string>
#include <vector>
#include "host/plugin.h"
#include "io/audiofile.h"
#include "loudness.h"
#include "tempomap.h"
#include "util.h"

namespace mq {

constexpr int kMaxBlock = 1024;    // longest segment handed to a plug-in
constexpr int kGrid = 32;          // automation resolution, aligned to the timeline
constexpr int kDeclick = 128;

// ---- immutable content ----------------------------------------------------

struct SeqNote { int64_t start, end; double beat; float cents, vel; int16_t key; };
struct SeqCcLane { int16_t cc; std::vector<int64_t> frame; std::vector<float> value; };
struct AudioClipRt {
    int64_t start, end;
    std::shared_ptr<AudioSource> src;
    double offset;                 // source frames, in the direction of play
    double ratio;                  // source frames per output frame
    float gain;
    int64_t fadeIn, fadeOut;
    bool reverse, loop;
};
struct TrackSeq {
    uint64_t gen = 0;              // unique per compilation
    std::vector<SeqNote> notes;    // by start
    std::vector<int64_t> noteEnd;  // running maximum of end: finds notes already sounding at a position
    std::vector<SeqCcLane> ccs;
    std::vector<AudioClipRt> clips;
    std::vector<int64_t> clipEnd;
};
enum class LaneKind : uint8_t { Vol, Pan, Mute, Send, Fx };
struct Lane {
    LaneKind kind = LaneKind::Vol;
    std::string target;            // send: destination id, fx: fx id
    uint32_t param = 0;
    struct Pt { int64_t frame; float v; uint8_t shape; };  // shape 0 hold, 1 linear, 2 smooth
    std::vector<Pt> pts;           // at least one
    // Volume and send lanes hold the cube root of the gain: a straight line
    // there sounds like an even fade all the way down to silence.
    float at(int64_t t) const;
};

// ---- things that live across snapshots ------------------------------------

struct FxRt {
    std::string id;
    std::shared_ptr<IPlugin> plug;           // destroyed on the main thread only
    std::atomic<bool> bypass{false}, dead{false}, bad{false};
    bool instrument = false;
    std::atomic<bool> bendAsCc{false};
    // audio thread only
    Ramp wet;
    bool fresh = true;
};
struct SendRt {                    // one per edge, keyed by source and destination
    std::atomic<float> level{1};   // linear gain
    DelayLine delay;
    Ramp gain;
    float lastLane = 0;
    bool fresh = true;
};
struct ActiveNote { int32_t voice; int16_t key; bool seq; float cents, vel; int64_t end; double beat; };
struct TrackRt {
    TrackRt();
    std::string id;
    uint32_t uid = 0;
    // written by the main thread, smoothed by the audio thread
    std::atomic<float> vol{1}, pan{0}, width{1};
    std::atomic<bool> mute{false}, audible{true};
    std::atomic<bool> monitor{false};
    std::atomic<int> inputChannel{-1};      // -1 none, 0 stereo, n mono channel n
    std::atomic<bool> recordMidi{false};
    // meters
    std::atomic<float> peakL{0}, peakR{0}, rmsL{0}, rmsR{0};
    std::atomic<bool> clip{false};
    // audio thread only
    std::vector<float> mem;
    float *work[4], *fxOut[2], *pre[2], *post[2], *tmp[2], *arr[5];
    std::vector<ActiveNote> active;         // capacity fixed
    std::vector<NoteEvent> notes;
    std::vector<ParamEvent> params;
    std::vector<CcEvent> ccs, wheel;        // wheel: with cc 129, for plug-ins that cannot retune single notes
    std::vector<NoteEvent> liveNotes;       // this segment's
    std::vector<CcEvent> liveCcs;
    float bend = 0, seqBend = 0;            // cents
    int32_t nextVoice = 0x40000000;
    Ramp rVol, rMute, rL, rR, rWidth;
    float lastArr[4] = {0, 0, 0, 0};
    int64_t tailPos = 0; int tailLeft = 0;  // audio still fading out after a jump
    int64_t fadeFrom = 0; int fadeDone = kDeclick;
    double msL = 0, msR = 0;
    uint64_t seqGen = 0;
    bool fresh = true;
};

struct SnapFx { std::shared_ptr<FxRt> rt; std::shared_ptr<DelayLine> dry; int latency; int latencyBefore; std::vector<int> lanes; };
struct SnapEdge { int src; std::shared_ptr<SendRt> rt; int delay; bool pre, sidechain; int lane; };  // lane: index into the source's lanes, or -1
struct SnapNode {
    std::shared_ptr<TrackRt> rt;
    std::shared_ptr<const TrackSeq> seq;
    std::shared_ptr<const std::vector<Lane>> lanes;
    std::vector<SnapFx> fx;
    std::vector<SnapEdge> in;
    int laneVol = -1, lanePan = -1, laneMute = -1;
    int latencyIn = 0, latencyOut = 0;
    bool sidechain = false;
};
struct Metronome { bool on = false; float volume = 0.5f; std::vector<float> accents; };
struct Snapshot {
    double sampleRate = 48000;
    TempoMap tempo;
    uint64_t tempoGen = 0;
    bool loopOn = false;
    int64_t loopStart = 0, loopEnd = 0;
    double loopStartBeat = 0, loopEndBeat = 0;
    Metronome metronome;
    std::vector<SnapNode> nodes;            // sources before destinations; the master is last
    std::vector<int> levelStart;            // nodes of one level do not depend on each other; ends with nodes.size()
    int latency = 0;
};

// ---- commands and events ---------------------------------------------------

struct Command {
    enum Type : uint8_t { Play, Stop, Pause, Locate, NoteOn, NoteOff, Bend, Cc, Panic, ResetLoudness } type = Stop;
    int64_t pos = 0, countInFrom = 0;       // Play: the clock starts at countInFrom, content enters at pos
    bool record = false;
    int64_t punchIn = INT64_MIN, punchOut = INT64_MAX, stopAt = INT64_MAX;
    uint32_t track = 0;
    int32_t voice = 0;
    int16_t key = 0, cc = 0;
    float cents = 0, value = 0;
    int64_t arrivalNs = 0;
};
struct RecEvent {
    enum Type : uint8_t { PassStart, PassEnd, NoteOn, NoteOff, Bend, Cc, Stopped } type;
    int64_t frame = 0;                      // timeline
    int64_t stream = 0;                     // PassStart, PassEnd: samples since the device started
    uint32_t track = 0;
    int32_t voice = 0;
    int16_t key = 0, cc = 0;
    float cents = 0, value = 0;
};
enum class PlayState : int { Stopped, Playing, Recording, CountIn, Paused };

int64_t nowNs();

// A sink for the device's input while audio is recorded.
class InputTap {
public:
    virtual ~InputTap() = default;
    virtual void push(int64_t stream, const float* const* in, int ch, int n) noexcept = 0;
};

class Processor {
public:
    explicit Processor(int workers = 0);
    ~Processor();

    // --- main thread ---
    void publish(std::shared_ptr<const Snapshot> s);
    std::shared_ptr<const Snapshot> snapshot() const { return cur_; }
    void collect();                          // frees snapshots the audio thread has left behind
    bool send(const Command& c);             // any thread but audio
    // Something unlinked while epoch() was `then` can be freed once passed().
    uint64_t epoch() const { return epoch_.load(std::memory_order_seq_cst); }
    static bool passed(uint64_t then, uint64_t now) { return !(then & 1) || now != then; }
    // Stops the callback from touching the graph; returns when it has left it.
    void suspend(bool on);
    void setLatency(int outFrames, int inFrames) { outLatency_.store(outFrames); inLatency_.store(inFrames); }
    int outputLatency() const { return outLatency_.load(); }
    int inputLatency() const { return inLatency_.load(); }
    void setTap(InputTap* t) { tap_.store(t); }
    void forceWorkers(bool on) { forceWorkers_.store(on); }
    void setOffline(bool on) { offline_ = on; }  // without a device: read files at once

    // --- audio thread ---
    void process(const float* const* in, int inCh, float* outL, float* outR, int n);

    // --- any thread ---
    PlayState state() const { return (PlayState)pubState_.load(); }
    int64_t position() const { return pubPos_.load(); }      // what the graph renders now
    int64_t heardPosition() const;                           // what comes out of the loudspeaker now
    int64_t stream() const { return pubStream_.load(); }
    double load() const { return load_.load(); }
    uint64_t starved() const { return starved_.load(); }     // audio pages that came too late
    LoudnessMeter loudness;
    Spsc<RecEvent> recorded{16384};

private:
    // One stretch of continuous timeline inside a segment, as seen by a node
    // that runs `latency` samples behind.
    struct Span { int off, n; int64_t t; bool moving, silent, jump, declick, retime, prevMoving; int64_t prev; };
    struct Hist { int64_t stream, t; bool moving, silent, declick, retime, prevMoving; int64_t prev; };
    struct Scratch { std::vector<float> l, r; };

    void segment(const float* const* in, int inCh, float* outL, float* outR, int n);
    void apply(const Command& c);
    void jumpTo(int64_t t, bool moving, bool silent, bool declick, bool retime = false);
    int spans(int latency, int n, Span* out) const;
    void runNode(int idx, int worker);
    void gatherNotes(const SnapNode& nd, TrackRt& t, const Span* sp, int ns);
    void renderClips(const SnapNode& nd, TrackRt& t, const Span* sp, int ns, int worker);
    enum class Pick { All, Before, From };
    void mixClips(const TrackSeq& q, int64_t t, int n, float* l, float* r, int worker, Pick pick, int64_t edge);
    void mixClip(const AudioClipRt& c, int64_t t, int n, float* l, float* r, int worker);
    void runFx(const SnapNode& nd, TrackRt& t, const Span* sp);
    void fader(const SnapNode& nd, TrackRt& t);
    void sumInputs(const SnapNode& nd, TrackRt& t, const Span* sp, int ns);
    void reanchor(const SnapNode& nd, TrackRt& t, int frame);
    static void addNote(TrackRt& t, int frame, NoteEvent::Type type, const ActiveNote& a, float bend, int16_t order);
    enum class Curve { Cube, PanL, PanR, Mute };
    void fillLane(const Lane& ln, const Span* sp, int ns, Curve c, float* out, float& last, bool fresh);
    void click(float* l, float* r, int n);
    void work(int worker);
    void runGraph();
    void endPass(int64_t early = 0);
    void setState(PlayState s) { state_ = s; pubState_.store((int)s); }

    static constexpr int kSpanMax = 40, kHist = 512;
    std::shared_ptr<const Snapshot> cur_;
    struct Retired { std::shared_ptr<const Snapshot> s; uint64_t e; };
    std::vector<Retired> retired_;
    std::atomic<const Snapshot*> live_{nullptr};
    std::atomic<uint64_t> epoch_{0};
    std::atomic<bool> suspended_{false}, forceWorkers_{false};
    Spsc<Command> queue_{8192};
    std::atomic_flag sendLock_ = ATOMIC_FLAG_INIT;
    std::atomic<int> outLatency_{0}, inLatency_{0};
    std::atomic<InputTap*> tap_{nullptr};

    // audio thread state
    const Snapshot* snap_ = nullptr;
    uint64_t tempoGen_ = 0;
    int64_t pos_ = 0, stream_ = 0, contentAt_ = 0, startPos_ = 0;
    double posBeat_ = 0;
    PlayState state_ = PlayState::Stopped;
    bool record_ = false, inPass_ = false;
    int64_t punchIn_ = 0, punchOut_ = INT64_MAX, stopAt_ = INT64_MAX;
    std::vector<Hist> hist_;
    size_t histCount_ = 0;                   // entries ever written; the newest is at (count - 1) % kHist
    int segN_ = 0;
    const float* const* segIn_ = nullptr;
    int segInCh_ = 0;
    int64_t cbNs_ = 0;
    bool offline_ = false, newSnap_ = false;
    struct { double phase = 0, inc = 0; float env = 0, dec = 0; } click_;
    std::vector<Scratch> scratch_;

    // published
    std::atomic<int64_t> pubPos_{0}, pubStream_{0}, pubNs_{0}, pubStart_{0};
    std::atomic<int> pubState_{0};
    std::atomic<bool> pubWrapped_{false};
    std::atomic<double> load_{0};
    std::atomic<uint64_t> starved_{0};

    struct Pool;
    std::unique_ptr<Pool> pool_;
};

}  // namespace mq
