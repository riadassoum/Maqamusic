// Turns what the audio thread logs into record.midi and record.audio events.
#pragma once
#include <condition_variable>
#include <functional>
#include <map>
#include <mutex>
#include <thread>
#include "graph.h"

namespace mq {

struct RecordedNote { double p, len; int key; float cents, vel; };
struct RecordedCc { double p; int cc; float value; };
struct MidiTake { uint32_t track; int pass; double start, len; std::vector<RecordedNote> notes; std::vector<RecordedCc> ccs; };
struct AudioTake { std::string track, file; int pass; double start, offset, beats; };

class Recorder : public InputTap {
public:
    explicit Recorder(Processor& p) : proc_(p) {}
    ~Recorder() override;
    struct AudioTrack { std::string id, name; int channel; };
    struct Setup {
        double rate = 48000;
        std::string dir;
        std::vector<AudioTrack> audio;
        int inputChannels = 0;
        int roundTrip = 0;      // frames from a sound being heard to its echo in the input
    };
    bool begin(const Setup& s, std::string& err);
    bool active() const { return active_; }
    // Main thread, regularly. Finished takes are handed over; returns true
    // once the recording has ended and everything has been handed over.
    bool poll(const TempoMap& tempo, const std::function<void(const MidiTake&)>& midi, const std::function<void(const AudioTake&)>& audio, bool deviceGone);
    void push(int64_t stream, const float* const* in, int ch, int n) noexcept override;

private:
    struct Open { uint32_t track; int32_t voice; int64_t frame; int key; float cents, vel; };
    struct Pass {
        int index; int64_t start, end = INT64_MAX, stream, streamEnd = INT64_MAX;
        std::map<uint32_t, MidiTake> tracks;
        std::vector<Open> open;
        bool midiDone = false, audioDone = false;
        std::vector<std::unique_ptr<AudioWriter>> files;
        std::vector<std::string> names;
        int64_t cursor = 0;
    };
    void event(const RecEvent& e, const TempoMap& t);
    void closeNote(Pass& p, const Open& o, int64_t frame, const TempoMap& t);
    void writeAudio(Pass& p, bool gone);
    MidiTake& take(Pass& p, uint32_t track, const TempoMap& t);

    Processor& proc_;
    Setup set_;
    bool active_ = false, stopped_ = false, begun_ = false;
    int64_t stopStream_ = 0;
    std::vector<std::unique_ptr<Pass>> passes_;
    std::vector<RecEvent> early_;             // played during the count-in
    std::vector<float> ring_;                 // the last seconds of input, interleaved
    int64_t ringFrames_ = 0, base_ = 0;
    std::atomic<int64_t> written_{0};         // stream position after the newest input
    std::atomic<bool> seen_{false};
    int count_ = 0, takeNo_ = 0;
    std::vector<float> tmp_;
};

}  // namespace mq
