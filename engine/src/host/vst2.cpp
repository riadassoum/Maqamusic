// VST 2 host: instruments and effects, 32 and 64 bit.
#include <cstdlib>
#include <map>
#include "host/base.h"
#include "host/editor.h"
#include "host/paramtext.h"
#include "host/voices.h"
#include "host/vst2abi.h"

namespace mq::host {
using namespace mq::vst2;
namespace {

int32_t gShellId = 0;      // which sub plug-in a shell should create
std::string gLoadingDir;   // the callback can ask for it before an effect exists

std::string fourcc(int32_t id) { return std::to_string(uint32_t(id)); }

vst_effect_t* instantiate(const std::string& path, int32_t shellId, HostCallback cb, std::string& err) {
    void* lib = loadLibrary(path, err);
    if (!lib) return nullptr;
    void* entry = nullptr;
    // "main" is what plug-ins from before 2.4 export.
    for (const char* n : {"VSTPluginMain", "main", "MAIN", "main_plugin"}) if ((entry = findSymbol(lib, n))) break;
    if (!entry) { err = "this file is not a VST 2 plug-in"; return nullptr; }
    gShellId = shellId;
    gLoadingDir = dirName(path);
    vst_effect_t* e = reinterpret_cast<EntryPoint>(entry)(cb);
    gShellId = 0;
    if (!e || e->magic_number != int32_t(VST_MAGICNUMBER) || !e->control) { err = "the plug-in did not start"; return nullptr; }
    return e;
}

intptr_t call(vst_effect_t* e, int32_t op, int32_t index = 0, intptr_t value = 0, void* ptr = nullptr, float opt = 0) {
    FpGuard g;
    return e->control(e, op, index, value, ptr, opt);
}

// Plug-ins overrun the official 8 and 24 byte limits.
std::string text(vst_effect_t* e, int32_t op, int32_t index = 0) {
    char buf[1024] = {};
    call(e, op, index, 0, buf);
    return fromUnknown(buf, sizeof buf);
}

void describe(vst_effect_t* e, const std::string& path, PluginDesc& d) {
    d.format = "vst2";
    d.path = path;
    d.uid = fourcc(e->unique_id);
    d.name = text(e, VST_EFFECT_OPCODE_EFFECT_NAME);
    if (d.name.empty()) d.name = text(e, VST_EFFECT_OPCODE_PRODUCT_NAME);
    if (d.name.empty()) d.name = baseName(path);
    d.vendor = text(e, VST_EFFECT_OPCODE_VENDOR_NAME);
    int32_t v = int32_t(call(e, VST_EFFECT_OPCODE_VENDOR_VERSION));
    if (!v) v = e->version;
    d.version = v >= 1000 && v < 100000 ? std::to_string(v / 1000) + "." + std::to_string(v / 100 % 10) + "." + std::to_string(v / 10 % 10) + "." + std::to_string(v % 10) : std::to_string(v);
    int cat = int(call(e, VST_EFFECT_OPCODE_CATEGORY));
    static const char* names[] = {"", "Effect", "Instrument", "Analyzer", "Mastering", "Spatial", "Delay", "External", "Restoration", "Offline", "Shell", "Generator"};
    d.category = cat > 0 && cat < 12 ? names[cat] : "";
    d.instrument = (e->flags & VST_EFFECT_FLAG_INSTRUMENT) || cat == VST_EFFECT_CATEGORY_INSTRUMENT;
    d.effect = !d.instrument && e->num_inputs > 0;
    if (!d.instrument && !d.effect) d.instrument = true;  // generators: no input, so they can only be a source
    d.bits = int(sizeof(void*) * 8);
}

class Vst2 final : public HostedPlugin, VoiceSink {
    vst_effect_t* e = nullptr;
    VoiceRouter router;
    BusBuffers ins, outs;
    TimeInfo time{};
    std::atomic<int> latencySamples{0};
    bool active = false, needRpn = true, mpeOn = false, centre = false;
    std::unique_ptr<EditorWindow> win;
    std::atomic<bool> ioChanged{false}, refreshWanted{false};
    std::atomic<uint64_t> wantSize{0};
    std::vector<ParamInfo> cached;
    std::string route = "bend";

    // The array handed over must stay valid until the next one: some plug-ins
    // keep the pointers instead of copying.
    static constexpr int kMaxEvents = 2048;
    std::vector<vst_event_midi_t> midi;
    std::vector<uint8_t> list;  // an EventList
    int nMidi = 0;

    static intptr_t __cdecl callback(vst_effect_t* fx, int32_t op, int32_t index, intptr_t value, void* ptr, float opt) {
        Vst2* self = fx ? static_cast<Vst2*>(fx->host_internal) : nullptr;
        switch (op) {
        case VST_HOST_OPCODE_VST_VERSION: return 2400;
        case VST_HOST_OPCODE_CURRENT_EFFECT_ID: return gShellId;
        case VST_HOST_OPCODE_VENDOR_NAME: case VST_HOST_OPCODE_PRODUCT_NAME:
            if (!ptr) return 0;
            strcpy(static_cast<char*>(ptr), op == VST_HOST_OPCODE_VENDOR_NAME ? kHostVendor : kHostName);
            return 1;
        case VST_HOST_OPCODE_VENDOR_VERSION: return 4000;
        case VST_HOST_OPCODE_LANGUAGE: return 1;
        case VST_HOST_OPCODE_GET_ACTIVE_THREAD: return tlsAudio ? VST_HOST_ACTIVE_THREAD_AUDIO : isMainThread() ? VST_HOST_ACTIVE_THREAD_INTERFACE : VST_HOST_ACTIVE_THREAD_UNKNOWN;
        case VST_HOST_OPCODE_SUPPORTS: {
            static const char* yes[] = {"sendVstEvents", "sendVstMidiEvent", "sendVstTimeInfo", "sizeWindow", "acceptIOChanges", "startStopProcess", "shellCategory", "supplyIdle"};
            for (auto s : yes) if (ptr && !strcmp(static_cast<char*>(ptr), s)) return 1;
            return 0;
        }
        case VST_HOST_OPCODE_GET_EFFECT_DIRECTORY: return reinterpret_cast<intptr_t>(self ? self->dirAnsi.c_str() : gLoadingDir.c_str());
        case VST_HOST_OPCODE_GET_SAMPLE_RATE: return self ? intptr_t(self->rate) : 48000;
        case VST_HOST_OPCODE_GET_BLOCK_SIZE: return self ? self->maxFrames : 512;
        }
        if (!self) return 0;
        switch (op) {
        case kHostGetTime: return reinterpret_cast<intptr_t>(&self->time);
        case VST_HOST_OPCODE_AUTOMATE: {
            PluginEvent ev;
            ev.type = PluginEvent::ParamEdited;
            ev.index = uint32_t(index);
            ev.value = opt;
            self->emit(std::move(ev));
            return 1;
        }
        case VST_HOST_OPCODE_IO_MODIFIED: self->ioChanged = true; return 1;
        case VST_HOST_OPCODE_REFRESH: self->refreshWanted = true; return 1;
        case VST_HOST_OPCODE_EDITOR_RESIZE:
            if (self->win && isMainThread()) self->win->setClientSize(index, int(value));
            else self->wantSize = uint64_t(uint32_t(index)) << 32 | uint32_t(value);
            return 1;
        case VST_HOST_OPCODE_PARAM_START_EDIT: case VST_HOST_OPCODE_PARAM_STOP_EDIT: return 1;
        }
        return 0;
    }
    std::string dirAnsi;

    void push(int frame, int b0, int b1, int b2) {
        if (nMidi >= kMaxEvents) return;
        auto& m = midi[size_t(nMidi++)];
        memset(&m, 0, sizeof m);
        m.event.type = VST_EVENT_TYPE_MIDI;
        m.event.size = sizeof m;
        m.event.offset = frame;
        m.midi.is_real_time = 1;
        m.midi.data[0] = char(b0);
        m.midi.data[1] = char(b1);
        m.midi.data[2] = char(b2);
    }
    // VoiceSink. cents is 0 unless the note-on route is chosen: with a bend
    // already exact, a plug-in that honours both would be off by the detune.
    void on(int f, int ch, int key, float vel, int32_t, double cents) override {
        push(f, 0x90 | ch, key, std::max(1, std::min(127, int(std::lround(vel * 127)))));
        if (nMidi) midi[size_t(nMidi - 1)].midi.tune = int8_t(std::max(-64L, std::min(63L, std::lround(cents))));
    }
    void off(int f, int ch, int key, float vel, int32_t) override { push(f, 0x80 | ch, key, std::max(0, std::min(127, int(std::lround(vel * 127))))); }
    void bend(int f, int ch, double b) override { int v = bend14(b); push(f, 0xE0 | ch, v & 127, v >> 7); }
    void cc(int f, int ch, int c, float v) override {
        int x = std::max(0, std::min(127, int(std::lround(v * 127))));
        if (c == 128) push(f, 0xD0 | ch, x, 0);
        else if (c >= 0 && c < 128) push(f, 0xB0 | ch, c, x);
    }
    void sendRange() {
        // A bend left over from another route would stay in force.
        if (centre) for (int c = 0; c < 16; ++c) bend(0, c, 0);
        centre = false;
        if (route == "mpe" || mpeOn) sendMpe(*this, mpeOn = route == "mpe");
        int semis = int(router.bendRange()), cents = int(std::lround((router.bendRange() - semis) * 100));
        for (int c = 0; c < 16; ++c) {
            if (!router.usable(c)) continue;
            for (auto p : {std::pair<int, int>{101, 0}, {100, 0}, {6, semis}, {38, cents}, {101, 127}, {100, 127}}) push(0, 0xB0 | c, p.first, p.second);
        }
    }

    void activate(bool on) {
        if (on == active) return;
        active = on;
        if (on) { call(e, VST_EFFECT_OPCODE_SUSPEND, 0, 1); call(e, VST_EFFECT_OPCODE_PROCESS_BEGIN); }
        else { call(e, VST_EFFECT_OPCODE_PROCESS_END); call(e, VST_EFFECT_OPCODE_SUSPEND, 0, 0); }
    }
    void setupBuffers() {
        // One main pair; anything beyond it are extra outputs and side chains.
        auto split = [](int n) { std::vector<int> v; if (n > 0) v.push_back(std::min(n, 2)); while (n > 2) { v.push_back(std::min(2, n - 2)); n -= 2; } return v; };
        ins.setup(split(e->num_inputs), maxFrames);
        outs.setup(split(e->num_outputs), maxFrames);
        latencySamples = std::max(0, e->delay);
    }
    void setupRouter(double range) {
        // Channel 10 is a drum kit in General MIDI players.
        auto m = modeOf(route);
        router.setup(m, route == "mpe" ? 0xFFFEu : m == VoiceRouter::Channels ? 0xFFFFu & ~(1u << 9) : 1u, range);
        needRpn = m == VoiceRouter::Channels || m == VoiceRouter::Mono || mpeOn || centre;
    }

public:
    Vst2() { midi.resize(kMaxEvents); list.resize(sizeof(EventList) + sizeof(void*) * kMaxEvents); setupRouter(2); }

    bool open(const PluginDesc& want, std::string& err) {
        int32_t id = 0;
        size_t slash = want.uid.find('/');  // "shell/sub"
        if (slash != std::string::npos) id = int32_t(strtoul(want.uid.c_str() + slash + 1, nullptr, 10));
        dirAnsi = dirName(want.path);
        e = instantiate(want.path, id, callback, err);
        if (!e) return false;
        e->host_internal = this;
        call(e, VST_EFFECT_OPCODE_CREATE);
        call(e, VST_EFFECT_OPCODE_SET_SAMPLE_RATE, 0, 0, nullptr, float(rate));
        call(e, VST_EFFECT_OPCODE_SET_BLOCK_SIZE, 0, maxFrames);
        describe(e, want.path, d);
        if (id) d.uid = want.uid;
        if (!want.name.empty()) d.name = want.name;
        setupBuffers();
        return true;
    }
    ~Vst2() override {
        if (!e) return;
        closeEditor();
        GateLock l(gate);
        activate(false);
        e->host_internal = nullptr;
        call(e, VST_EFFECT_OPCODE_DESTROY);
    }

    bool prepare(double sr, int frames, std::string& err) override {
        GateLock l(gate);
        activate(false);
        rate = sr;
        maxFrames = frames;
        call(e, VST_EFFECT_OPCODE_SET_SAMPLE_RATE, 0, 0, nullptr, float(sr));
        call(e, VST_EFFECT_OPCODE_SET_BLOCK_SIZE, 0, frames);
        setupBuffers();
        setupRouter(router.bendRange());
        time.sampleRate = sr;
        time.tempo = 120;
        time.timeSigNumerator = time.timeSigDenominator = 4;
        time.flags = kTempoValid | kTimeSigValid;
        activate(true);
        latencySamples = std::max(0, e->delay);
        prepared = true;
        return true;
    }
    void release() override { GateLock l(gate); prepared = false; activate(false); }

    void run(const ProcessData& p) noexcept override {
        AudioScope as;
        FpGuard fp;
        if (p.transport) {
            auto& t = *p.transport;
            int32_t f = kPpqValid | kTempoValid | kBarsValid | kTimeSigValid;
            if (t.playing) f |= kTransportPlaying;
            if (t.recording) f |= kTransportRecording;
            if (t.looping) f |= kTransportCycle | kCycleValid;
            if ((time.flags ^ f) & (kTransportPlaying | kTransportRecording | kTransportCycle)) f |= kTransportChanged;
            time.samplePos = double(t.samplePos);
            time.sampleRate = rate;
            time.ppqPos = t.ppqPos;
            time.tempo = t.bpm;
            time.barStartPos = t.barStartPpq;
            time.cycleStartPos = t.loopStartPpq;
            time.cycleEndPos = t.loopEndPpq;
            time.timeSigNumerator = t.numerator;
            time.timeSigDenominator = t.denominator;
            time.flags = f;
        }
        nMidi = 0;
        if (needRpn && d.instrument) { needRpn = false; sendRange(); }
        if (resetWanted.exchange(false) && played.exchange(false)) router.allOff(*this);
        for (int i = 0; i < p.paramCount; ++i)
            if (p.params[i].index < uint32_t(e->num_params)) e->set_parameter(e, p.params[i].index, float(p.params[i].value));
        inOrder(p, [&](const NoteEvent* n, const CcEvent* c) { if (n) router.note(*n, *this); else router.controller(*c, *this); });
        if (nMidi) {
            auto* evs = reinterpret_cast<EventList*>(list.data());
            evs->count = nMidi;
            evs->reserved = 0;
            for (int i = 0; i < nMidi; ++i) evs->events[i] = &midi[size_t(i)].event;
            e->control(e, VST_EFFECT_OPCODE_EVENT, 0, 0, evs, 0);
        }
        ins.load(p);
        outs.clear(p.frames);
        if ((e->flags & VST_EFFECT_FLAG_SUPPORTS_FLOAT) && e->process_float) e->process_float(e, ins.ptrs.data(), outs.ptrs.data(), p.frames);
        else if (e->process) e->process(e, ins.ptrs.data(), outs.ptrs.data(), p.frames);
        outs.store(p);
    }

    int latency() const override { return latencySamples; }
    double tailSeconds() const override {
        intptr_t t = call(e, VST_EFFECT_OPCODE_TAIL_SAMPLES);
        if (t == 1) return 0;                 // "no tail"
        return t > 1 ? std::min(60.0, double(t) / rate) : 2.0;  // 0 means unknown
    }

    std::vector<ParamInfo> params() override {
        std::vector<ParamInfo> out;
        for (int i = 0; i < e->num_params; ++i) {
            ParamInfo p;
            p.index = uint32_t(i);
            p.id = std::to_string(i);
            p.name = text(e, VST_EFFECT_OPCODE_PARAM_NAME, i);
            p.unit = text(e, VST_EFFECT_OPCODE_PARAM_LABEL, i);
            p.automatable = call(e, VST_EFFECT_OPCODE_PARAM_IS_AUTOMATABLE, i) != 0;
            struct { vst_parameter_properties_t v; char spare[256]; } x;
            memset(&x, 0, sizeof x);
            if (call(e, VST_EFFECT_OPCODE_PARAM_PROPERTIES, i, 0, &x.v) == 1) {
                std::string n = fromUnknown(x.v.name, sizeof x.v.name);
                if (n.size() > p.name.size()) p.name = n;
                if (x.v.flags & VST_PARAMETER_FLAG_CATEGORY) p.group = fromUnknown(x.v.category_label, sizeof x.v.category_label);
                if (x.v.flags & VST_PARAMETER_FLAG_SWITCH) p.steps = 1;
                else if ((x.v.flags & VST_PARAMETER_FLAG_INTEGER_LIMITS) && x.v.max_value_i32 > x.v.min_value_i32) p.steps = x.v.max_value_i32 - x.v.min_value_i32;
            }
            p.hidden = p.name.empty() || p.name == "-";
            if (p.name.empty()) p.name = "Parameter " + std::to_string(i + 1);
            out.push_back(std::move(p));
        }
        // VST 2 has no default values; what the fresh plug-in shows is the best answer.
        if (cached.size() != out.size()) { for (auto& p : out) p.def = getParam(p.index); cached = out; }
        else for (size_t i = 0; i < out.size(); ++i) out[i].def = cached[i].def;
        return out;
    }
    double getParam(uint32_t i) override { return i < uint32_t(e->num_params) ? double(e->get_parameter(e, i)) : 0; }
    void setParam(uint32_t i, double v) override { if (i < uint32_t(e->num_params)) { FpGuard g; e->set_parameter(e, i, float(v)); } }
    std::string paramText(uint32_t i, double v) override {
        if (i >= uint32_t(e->num_params)) return {};
        float now = e->get_parameter(e, i);
        // VST 2 can only show the current value, so borrow the parameter briefly.
        bool other = std::fabs(now - v) > 1e-6;
        GateLock* l = other ? new GateLock(gate) : nullptr;
        if (other) e->set_parameter(e, i, float(v));
        std::string t = text(e, VST_EFFECT_OPCODE_PARAM_VALUE_TO_STRING, int(i));
        if (other) e->set_parameter(e, i, now);
        delete l;
        std::string unit = text(e, VST_EFFECT_OPCODE_PARAM_LABEL, int(i));
        if (!unit.empty() && !endsWithNoCase(t, unit.c_str())) t += " " + unit;
        return t;
    }
    bool textToParam(uint32_t i, const std::string& s, double& v) override {
        if (i >= uint32_t(e->num_params)) return false;
        GateLock l(gate);
        float now = e->get_parameter(e, i);
        if (call(e, VST_EFFECT_OPCODE_PARAM_VALUE_FROM_STRING, int(i), 0, nullptr)) {
            std::string copy = s;
            copy.resize(copy.size() + 64);
            if (call(e, VST_EFFECT_OPCODE_PARAM_VALUE_FROM_STRING, int(i), 0, &copy[0])) {
                v = e->get_parameter(e, i);
                e->set_parameter(e, i, now);
                return true;
            }
        }
        return searchText(s, 0, [&](double x) { return paramText(i, x); }, v);
    }

    std::vector<std::string> presets() override {
        std::vector<std::string> out;
        for (int i = 0; i < e->num_programs && i < 4096; ++i) {
            char buf[1024] = {};
            std::string n;
            if (call(e, kPlugProgramNameIndexed, i, 0, buf)) n = fromUnknown(buf, sizeof buf);
            else if (i == currentPreset()) n = text(e, VST_EFFECT_OPCODE_PROGRAM_GET_NAME);
            out.push_back(n.empty() ? "Program " + std::to_string(i + 1) : n);
        }
        return out;
    }
    int currentPreset() override { return e->num_programs > 0 ? std::max(0, int(call(e, VST_EFFECT_OPCODE_PROGRAM_GET))) : -1; }
    bool loadPreset(int i) override {
        if (i < 0 || i >= e->num_programs) return false;
        GateLock l(gate);
        call(e, VST_EFFECT_OPCODE_PROGRAM_SET_BEGIN);
        call(e, VST_EFFECT_OPCODE_PROGRAM_SET, 0, i);
        call(e, VST_EFFECT_OPCODE_PROGRAM_SET_END);
        needRpn = route != "noteon" && route != "none";  // a new sound may reset the range
        emit(PluginEvent::ParamsChanged);
        return true;
    }

    // The state is an ordinary .fxb bank, or .fxp for plug-ins without chunks.
    bool saveState(std::vector<uint8_t>& out) override {
        out.clear();
        GateLock l(gate);
        auto str = [&](const char* s) { out.insert(out.end(), s, s + 4); };
        bool chunky = e->flags & VST_EFFECT_FLAG_CHUNKS;
        std::vector<uint8_t> body;
        if (chunky) {
            void* data = nullptr;
            intptr_t n = call(e, VST_EFFECT_OPCODE_GET_CHUNK_DATA, 0, 0, &data);
            if (n <= 0 || !data) return false;
            body.assign(static_cast<uint8_t*>(data), static_cast<uint8_t*>(data) + n);
        }
        auto program = [&](std::vector<uint8_t>& v) {
            std::vector<uint8_t> b;
            putBe32(b, 1);
            putBe32(b, uint32_t(e->unique_id));
            putBe32(b, uint32_t(e->version));
            putBe32(b, uint32_t(e->num_params));
            char name[1024] = {};
            call(e, VST_EFFECT_OPCODE_PROGRAM_GET_NAME, 0, 0, name);
            b.insert(b.end(), name, name + 28);
            for (int i = 0; i < e->num_params; ++i) {
                float f = e->get_parameter(e, uint32_t(i));
                uint32_t u;
                memcpy(&u, &f, 4);
                putBe32(b, u);
            }
            const char* t = "CcnK";
            v.insert(v.end(), t, t + 4);
            putBe32(v, uint32_t(b.size() + 4));
            t = "FxCk";
            v.insert(v.end(), t, t + 4);
            v.insert(v.end(), b.begin(), b.end());
        };
        // Without chunks only the sound in use is kept: walking through the other
        // programs would be heard, and some plug-ins lose unsaved edits by it.
        if (!chunky) { program(out); return true; }
        str("CcnK");
        putBe32(out, 0);
        str("FBCh");
        putBe32(out, 2);
        putBe32(out, uint32_t(e->unique_id));
        putBe32(out, uint32_t(e->version));
        putBe32(out, uint32_t(e->num_programs));
        int cur = currentPreset();
        putBe32(out, uint32_t(std::max(0, cur)));
        out.resize(out.size() + 124);
        putBe32(out, uint32_t(body.size()));
        out.insert(out.end(), body.begin(), body.end());
        uint32_t size = uint32_t(out.size() - 8);
        for (int i = 0; i < 4; ++i) out[4 + size_t(i)] = uint8_t(size >> (24 - 8 * i));
        return true;
    }

    bool loadProgram(const uint8_t* p, size_t n, size_t& used) {
        if (n < 60 || memcmp(p, "CcnK", 4) || be32(p + 16) != uint32_t(e->unique_id)) return false;
        bool chunk = !memcmp(p + 8, "FPCh", 4);
        if (!chunk && memcmp(p + 8, "FxCk", 4)) return false;
        char name[64] = {};
        memcpy(name, p + 28, 28);
        if (chunk) {
            size_t len = be32(p + 56);
            if (len > n - 60) return false;
            std::vector<uint8_t> copy(p + 60, p + 60 + len);
            call(e, VST_EFFECT_OPCODE_SET_CHUNK_DATA, 1, intptr_t(len), copy.data());
            used = 60 + len;
        } else {
            size_t count = be32(p + 24);
            if (count > (n - 56) / 4) return false;
            call(e, VST_EFFECT_OPCODE_PROGRAM_SET_NAME, 0, 0, name);
            for (size_t i = 0; i < count && i < size_t(e->num_params); ++i) {
                uint32_t u = be32(p + 56 + i * 4);
                float f;
                memcpy(&f, &u, 4);
                if (std::isfinite(f)) e->set_parameter(e, uint32_t(i), f);
            }
            used = 56 + count * 4;
        }
        return true;
    }
    bool loadState(const uint8_t* p, size_t n) override {
        if (n < 60 || memcmp(p, "CcnK", 4) || be32(p + 16) != uint32_t(e->unique_id)) return false;
        GateLock l(gate);
        bool ok = false;
        size_t used = 0;
        if (!memcmp(p + 8, "FPCh", 4) || !memcmp(p + 8, "FxCk", 4)) ok = loadProgram(p, n, used);
        else if (!memcmp(p + 8, "FBCh", 4) && n >= 160) {
            size_t len = be32(p + 156);
            if (len <= n - 160) {
                std::vector<uint8_t> copy(p + 160, p + 160 + len);
                call(e, VST_EFFECT_OPCODE_SET_CHUNK_DATA, 0, intptr_t(len), copy.data());
                ok = true;
            }
        } else if (!memcmp(p + 8, "FxBk", 4) && n >= 156) {
            size_t at = 156;
            int count = int(std::min<uint32_t>(be32(p + 24), uint32_t(std::max(0, e->num_programs))));
            ok = true;
            for (int i = 0; ok && i < count; ++i) {
                call(e, VST_EFFECT_OPCODE_PROGRAM_SET, 0, i);
                ok = loadProgram(p + at, n - at, used);
                at += used;
            }
            int cur = int(be32(p + 12)) >= 2 ? int(be32(p + 28)) : 0;
            call(e, VST_EFFECT_OPCODE_PROGRAM_SET, 0, cur < e->num_programs ? cur : 0);
        }
        latencySamples = std::max(0, e->delay);
        needRpn = route != "noteon" && route != "none";  // a new sound may reset the range
        emit(PluginEvent::ParamsChanged);
        return ok;
    }

    bool hasEditor() override { return e->flags & VST_EFFECT_FLAG_EDITOR; }
    bool openEditor(const std::string& title) override {
        if (!hasEditor()) return false;
        if (win) { win->show(); return true; }
        auto rect = [&](int& w, int& h) {
            vst_rect_t* r = nullptr;
            call(e, VST_EFFECT_OPCODE_EDITOR_GET_RECT, 0, 0, &r);
            if (r && r->right > r->left && r->bottom > r->top) { w = r->right - r->left; h = r->bottom - r->top; }
        };
        int w = 600, h = 400;
        rect(w, h);
        win = EditorWindow::create(title, w, h, false);
        if (!win) return false;
        win->onClose = [this] { closeEditor(); emit(PluginEvent::EditorClosed); };
        call(e, VST_EFFECT_OPCODE_EDITOR_OPEN, 0, 0, win->handle());
        rect(w, h);  // many only know their size once open
        win->setClientSize(w, h);
        win->show();
        return true;
    }
    void closeEditor() override {
        if (!win) return;
        call(e, VST_EFFECT_OPCODE_EDITOR_CLOSE);
        win.reset();
    }

    std::string microtuning() const override { return d.instrument ? microtuningOf(route) : "none"; }
    std::vector<std::string> tuningRoutes() override { return d.instrument ? std::vector<std::string>{"bend", "mpe", "noteon", "mono", "none"} : std::vector<std::string>{}; }
    std::string tuning() const override { return d.instrument ? route : "none"; }
    bool setTuning(const std::string& r) override {
        GateLock l(gate);
        auto ok = tuningRoutes();
        if (std::find(ok.begin(), ok.end(), r) == ok.end()) return false;
        double range = r == "mpe" ? kMpeRange : route == "mpe" ? 2 : router.bendRange();
        route = r;
        centre = true;
        setupRouter(range);
        return true;
    }
    double bendRange() const override { return router.bendRange(); }
    void setBendRange(double r) override { GateLock l(gate); setupRouter(std::max(1.0, std::min(96.0, r))); }
    void setOffline(bool on) override { rendering = on; }

    void onIdle() override {
        if (win) call(e, VST_EFFECT_OPCODE_EDITOR_KEEP_ALIVE);
        if (uint64_t s = wantSize.exchange(0)) if (win) win->setClientSize(int(s >> 32), int(uint32_t(s)));
        if (ioChanged.exchange(false)) {
            GateLock l(gate);
            bool was = active;
            activate(false);
            setupBuffers();
            activate(was);
            emit(PluginEvent::LatencyChanged);
        }
        if (refreshWanted.exchange(false)) emit(PluginEvent::ParamsChanged);
    }
};

}  // namespace

std::unique_ptr<IPlugin> createVst2(const PluginDesc& d, std::string& err) {
    auto p = std::make_unique<Vst2>();
    if (!p->open(d, err)) return nullptr;
    p->applyTuning(d);
    return p;
}

static intptr_t __cdecl probeCallback(vst_effect_t*, int32_t op, int32_t, intptr_t, void* ptr, float) {
    switch (op) {
    case VST_HOST_OPCODE_VST_VERSION: return 2400;
    case VST_HOST_OPCODE_CURRENT_EFFECT_ID: return gShellId;
    case VST_HOST_OPCODE_GET_SAMPLE_RATE: return 48000;
    case VST_HOST_OPCODE_GET_BLOCK_SIZE: return 512;
    case VST_HOST_OPCODE_LANGUAGE: return 1;
    case VST_HOST_OPCODE_GET_ACTIVE_THREAD: return VST_HOST_ACTIVE_THREAD_INTERFACE;
    case VST_HOST_OPCODE_GET_EFFECT_DIRECTORY: return reinterpret_cast<intptr_t>(gLoadingDir.c_str());
    case VST_HOST_OPCODE_VENDOR_NAME: case VST_HOST_OPCODE_PRODUCT_NAME:
        if (ptr) strcpy(static_cast<char*>(ptr), op == VST_HOST_OPCODE_VENDOR_NAME ? kHostVendor : kHostName);
        return ptr != nullptr;
    case VST_HOST_OPCODE_SUPPORTS: return ptr && !strcmp(static_cast<char*>(ptr), "shellCategory");
    }
    return 0;
}

bool probeVst2(const std::string& path, std::vector<PluginDesc>& out, std::string& err) {
    vst_effect_t* e = instantiate(path, 0, probeCallback, err);
    if (!e) return false;
    call(e, VST_EFFECT_OPCODE_CREATE);
    PluginDesc d;
    if (call(e, VST_EFFECT_OPCODE_CATEGORY) == VST_EFFECT_CATEGORY_CONTAINER) {
        std::vector<std::pair<int32_t, std::string>> subs;
        for (int i = 0; i < 1000; ++i) {
            char name[1024] = {};
            int32_t id = int32_t(call(e, VST_EFFECT_OPCODE_CONTAINER_NEXT_EFFECT_ID, 0, 0, name));
            if (!id) break;
            subs.push_back({id, fromUnknown(name, sizeof name)});
        }
        std::string shell = fourcc(e->unique_id);
        for (auto& s : subs) {
            vst_effect_t* x = instantiate(path, s.first, probeCallback, err);
            if (!x) continue;
            call(x, VST_EFFECT_OPCODE_CREATE);
            describe(x, path, d);
            d.uid = shell + "/" + fourcc(s.first);
            if (!s.second.empty()) d.name = s.second;
            out.push_back(d);
            call(x, VST_EFFECT_OPCODE_DESTROY);
        }
        return !out.empty();
    }
    describe(e, path, d);
    out.push_back(d);
    // The caller has its answer; plug-ins that crash while closing no longer matter.
    return true;
}

}  // namespace mq::host
