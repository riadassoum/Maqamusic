// The seam between the core and the plug-in formats. See ARCHITECTURE.md.
#pragma once
#include <cstddef>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace mq {

// key + cents is the pitch wanted. For Tune, cents is again the whole offset
// from key, not a change relative to the previous value. Voices are matched by
// voiceId everywhere.
struct NoteEvent {
    int32_t frame;
    enum Type : uint8_t { On, Off, Choke, Tune } type;
    int32_t voiceId;
    int16_t key;
    float velocity;
    float cents;
    int16_t channel;
};
struct ParamEvent { int32_t frame; uint32_t index; double value; };  // value normalised 0..1
// cc 128 = channel pressure (0..1), 129 = pitch wheel: -1..1 is exactly -2..+2
// semitones on top of every voice's own tuning. Other controllers are 0..1.
struct CcEvent { int32_t frame; int16_t channel; int16_t cc; float value; };
struct TransportInfo {
    double sampleRate, bpm, ppqPos, barStartPpq, loopStartPpq, loopEndPpq;
    int64_t samplePos;
    int numerator, denominator;
    bool playing, recording, looping;
};
// Events are sorted by frame. in and out never alias. Channels 2 and 3 of in,
// when inCh is 4, are the side chain.
struct ProcessData {
    int frames;
    const float* const* in;
    float* const* out;
    int inCh, outCh;
    const NoteEvent* notes; int noteCount;
    const ParamEvent* params; int paramCount;
    const CcEvent* ccs; int ccCount;
    const TransportInfo* transport;
};
struct ParamInfo {
    uint32_t index = 0;
    std::string id, name, unit, group;
    double def = 0;
    int steps = 0;  // 0 = continuous, otherwise number of steps between min and max
    bool automatable = true, readOnly = false, hidden = false, bypass = false;
};
struct PluginDesc {
    std::string format, path, uid, name, vendor, version, category;
    bool instrument = false, effect = false;
    int bits = 0;
    // How exact pitch reaches this plug-in: "" = not measured yet, otherwise
    // expression, noteon, bend, mpe, copies, mono or none. Filled by the scan.
    std::string tuning;
    bool tuningVerified = false;
    double bendRange = 2;
};
struct PluginEvent {
    enum Type : uint8_t { ParamEdited, ParamsChanged, LatencyChanged, StateDirty, EditorClosed, Crashed,
        Notice } type;
    uint32_t index = 0;
    double value = 0;
    std::string text;  // Notice: "copies_memory" or "copies_cpu", no further copy is made
};

class IPlugin {
public:
    virtual ~IPlugin() = default;
    virtual const PluginDesc& desc() const = 0;
    virtual bool prepare(double sampleRate, int maxFrames, std::string& err) = 0;  // main thread
    virtual void release() = 0;
    virtual void process(const ProcessData&) noexcept = 0;  // audio thread: no locks, no allocation
    virtual void reset() = 0;                               // silence every voice, at the latest in the next process()
    virtual int latency() const = 0;
    virtual double tailSeconds() const = 0;
    virtual std::vector<ParamInfo> params() = 0;
    virtual double getParam(uint32_t) = 0;
    virtual void setParam(uint32_t, double) = 0;            // main thread, may overlap process()
    virtual std::string paramText(uint32_t, double) = 0;
    virtual bool textToParam(uint32_t, const std::string&, double&) = 0;
    virtual std::vector<std::string> presets() = 0;
    virtual int currentPreset() = 0;
    virtual bool loadPreset(int) = 0;
    virtual bool saveState(std::vector<uint8_t>&) = 0;
    virtual bool loadState(const uint8_t*, size_t) = 0;
    virtual bool hasEditor() = 0;
    virtual bool openEditor(const std::string& title) = 0;
    virtual void closeEditor() = 0;
    virtual bool alive() const = 0;
    virtual std::string microtuning() const = 0;            // "per-note", "pitch-bend", "copies", "mono", "none"

    virtual bool pollEvent(PluginEvent&) { return false; }  // main thread, drained regularly
    virtual void setOffline(bool) {}                        // main thread, around a render
    virtual double bendRange() const { return 2; }          // semitones, for pitch-bend plug-ins
    virtual void setBendRange(double) {}
    virtual std::vector<std::string> tuningRoutes() { return {}; }  // usable ones, best guess first
    virtual std::string tuning() const { return "none"; }           // the route in force
    virtual bool tuningVerified() const { return false; }
    virtual bool setTuning(const std::string& route) { return false; }  // main thread
    virtual double reductionDb() const { return 0; }                // dynamics: present gain reduction
};

std::unique_ptr<IPlugin> createPlugin(const PluginDesc&, bool isolated, std::string& err);  // host team
std::unique_ptr<IPlugin> createBuiltin(const std::string& uid, std::string& err);           // core team, format "builtin"

}  // namespace mq
