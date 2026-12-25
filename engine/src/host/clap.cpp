// CLAP host.
#include <clap/clap.h>
#include <clap/factory/preset-discovery.h>
#include <cmath>
#include <functional>
#include <map>
#include "host/base.h"
#include "host/editor.h"
#include "host/paramtext.h"
#include "host/voices.h"

namespace mq::host {
namespace {

struct ClapModule { const clap_plugin_entry_t* entry = nullptr; const clap_plugin_factory_t* factory = nullptr; };

bool openModule(const std::string& path, ClapModule& m, std::string& err) {
    static std::map<std::string, ClapModule> loaded;
    auto it = loaded.find(path);
    if (it != loaded.end()) { m = it->second; return true; }
    void* lib = loadLibrary(path, err);
    if (!lib) return false;
    m.entry = static_cast<const clap_plugin_entry_t*>(findSymbol(lib, "clap_entry"));
    if (!m.entry) { err = "this file is not a CLAP plug-in"; return false; }
    if (!clap_version_is_compatible(m.entry->clap_version)) { err = "made for an unfinished version of CLAP"; return false; }
    if (!m.entry->init(path.c_str())) { err = "the plug-in did not start"; return false; }
    m.factory = static_cast<const clap_plugin_factory_t*>(m.entry->get_factory(CLAP_PLUGIN_FACTORY_ID));
    if (!m.factory) { err = "the file contains no plug-in"; return false; }
    loaded[path] = m;
    return true;
}

std::string str(const char* s) { return s ? fromUnknown(s, 4096) : std::string(); }

void describe(const clap_plugin_descriptor_t* c, const std::string& path, PluginDesc& d) {
    d.format = "clap";
    d.path = path;
    d.uid = c->id;
    d.name = str(c->name);
    d.vendor = str(c->vendor);
    d.version = str(c->version);
    d.category.clear();
    d.instrument = d.effect = false;
    for (auto f = c->features; f && *f; ++f) {
        std::string s = *f;
        if (s == CLAP_PLUGIN_FEATURE_INSTRUMENT) d.instrument = true;
        else if (s == CLAP_PLUGIN_FEATURE_AUDIO_EFFECT || s == CLAP_PLUGIN_FEATURE_ANALYZER) d.effect = true;
        else if (s != CLAP_PLUGIN_FEATURE_STEREO && s != CLAP_PLUGIN_FEATURE_MONO) { if (!d.category.empty()) d.category += ", "; d.category += s; }
    }
    if (!d.instrument && !d.effect) d.effect = true;
    d.bits = int(sizeof(void*) * 8);
}

union AnyEvent {
    clap_event_header_t h;
    clap_event_note_t note;
    clap_event_note_expression_t expr;
    clap_event_param_value_t param;
    clap_event_midi_t midi;
};

struct ParamEntry { clap_param_info_t info; ParamInfo pub; };
struct Change { uint32_t index; double value; };

class Clap final : public HostedPlugin, VoiceSink {
    const clap_plugin_t* p = nullptr;
    clap_host_t host{};
    const clap_plugin_params_t* xParams = nullptr;
    const clap_plugin_state_t* xState = nullptr;
    const clap_plugin_gui_t* xGui = nullptr;
    const clap_plugin_latency_t* xLatency = nullptr;
    const clap_plugin_tail_t* xTail = nullptr;
    const clap_plugin_timer_support_t* xTimer = nullptr;
    const clap_plugin_audio_ports_t* xAudio = nullptr;
    const clap_plugin_note_ports_t* xNotes = nullptr;
    const clap_plugin_render_t* xRender = nullptr;
    const clap_plugin_preset_load_t* xPreset = nullptr;

    std::vector<ParamEntry> plist;
    std::map<clap_id, uint32_t> byId;
    // Values set by us that process() has not delivered yet.
    std::unique_ptr<std::atomic<int>[]> pending;
    std::vector<double> shadow;
    Spsc<Change, 4096> toAudio;
    Spsc<Change, 4096> toMain;  // edits made in the plug-in

    VoiceRouter router;
    BusBuffers ins, outs;
    std::vector<clap_audio_buffer_t> inBufs, outBufs;
    static constexpr int kMaxEvents = 4096;
    std::vector<AnyEvent> evs;
    int nEvs = 0;
    int64_t steady = 0;
    bool active = false, processing = false;
    uint32_t dialects = 0;
    bool viaMidi = false, mpe = false;
    std::string route = "none";
    double range = 2;
    bool needRpn = true, mpeOn = false, centre = false;
    std::atomic<int> latencySamples{0};
    std::atomic<bool> wantRestart{false}, wantCallback{false}, wantFlush{false}, wantRescan{false}, wantDirty{false}, wantLatency{false}, guiGone{false};
    std::atomic<uint64_t> wantSize{0};
    std::map<clap_id, std::pair<int64_t, int64_t>> timers;  // period, next
    clap_id nextTimer = 1;
    std::unique_ptr<EditorWindow> win;
    bool guiMade = false, floating = false;

    struct Preset { std::string name, location, key; uint32_t kind; };
    std::vector<Preset> found;
    bool presetsRead = false;
    int preset = -1;

    static Clap* self(const clap_host_t* h) { return static_cast<Clap*>(h->host_data); }

    static const void* CLAP_ABI getExtension(const clap_host_t*, const char* id) {
        static const clap_host_thread_check_t check = {[](const clap_host_t*) { return isMainThread() && !tlsAudio; }, [](const clap_host_t*) { return tlsAudio; }};
        static const clap_host_log_t log = {[](const clap_host_t* h, clap_log_severity s, const char* m) { if (s >= CLAP_LOG_ERROR) logLine("%s: %s", self(h)->d.name.c_str(), m); }};
        static const clap_host_params_t params = {
            [](const clap_host_t* h, clap_param_rescan_flags) { self(h)->wantRescan = true; },
            [](const clap_host_t*, clap_id, clap_param_clear_flags) {},
            [](const clap_host_t* h) { self(h)->wantFlush = true; }};
        static const clap_host_state_t state = {[](const clap_host_t* h) { self(h)->wantDirty = true; }};
        static const clap_host_latency_t latency = {[](const clap_host_t* h) { self(h)->wantLatency = true; }};
        static const clap_host_tail_t tail = {[](const clap_host_t*) {}};
        static const clap_host_timer_support_t timer = {
            [](const clap_host_t* h, uint32_t ms, clap_id* id) {
                auto* s = self(h);
                int64_t period = std::max(10u, ms);
                *id = s->nextTimer++;
                s->timers[*id] = {period, nowMs() + period};
                return true;
            },
            [](const clap_host_t* h, clap_id id) { return self(h)->timers.erase(id) > 0; }};
        static const clap_host_audio_ports_t audio = {[](const clap_host_t*, uint32_t) { return false; }, [](const clap_host_t*, uint32_t) {}};
        static const clap_host_note_ports_t notes = {[](const clap_host_t*) -> uint32_t { return CLAP_NOTE_DIALECT_CLAP | CLAP_NOTE_DIALECT_MIDI | CLAP_NOTE_DIALECT_MIDI_MPE; }, [](const clap_host_t*, uint32_t) {}};
        static const clap_host_gui_t gui = {
            [](const clap_host_t*) {},
            [](const clap_host_t* h, uint32_t w, uint32_t hh) {
                auto* s = self(h);
                if (!s->win) return false;
                if (isMainThread()) s->win->setClientSize(int(w), int(hh)); else s->wantSize = uint64_t(w) << 32 | hh;
                return true;
            },
            [](const clap_host_t* h) { if (self(h)->win) self(h)->win->show(); return true; },
            [](const clap_host_t* h) { self(h)->guiGone = true; return true; },
            [](const clap_host_t* h, bool) { self(h)->guiGone = true; }};
        static const clap_host_preset_load_t preset = {
            [](const clap_host_t* h, uint32_t, const char*, const char*, int32_t, const char* m) { logLine("%s: preset: %s", self(h)->d.name.c_str(), m ? m : ""); },
            [](const clap_host_t*, uint32_t, const char*, const char*) {}};
        const std::pair<const char*, const void*> all[] = {
            {CLAP_EXT_THREAD_CHECK, &check}, {CLAP_EXT_LOG, &log}, {CLAP_EXT_PARAMS, &params}, {CLAP_EXT_STATE, &state},
            {CLAP_EXT_LATENCY, &latency}, {CLAP_EXT_TAIL, &tail}, {CLAP_EXT_TIMER_SUPPORT, &timer}, {CLAP_EXT_AUDIO_PORTS, &audio},
            {CLAP_EXT_NOTE_PORTS, &notes}, {CLAP_EXT_GUI, &gui}, {CLAP_EXT_PRESET_LOAD, &preset}, {CLAP_EXT_PRESET_LOAD_COMPAT, &preset}};
        for (auto& e : all) if (id && !strcmp(id, e.first)) return e.second;
        return nullptr;
    }

    template <class T> const T* ext(const char* id) { return static_cast<const T*>(p->get_extension(p, id)); }

    // CLAP parameters use plain values, the engine 0..1.
    double toPlain(const ParamEntry& e, double v) const {
        double x = e.info.min_value + std::max(0.0, std::min(1.0, v)) * (e.info.max_value - e.info.min_value);
        return e.info.flags & CLAP_PARAM_IS_STEPPED ? std::round(x) : x;
    }
    double toNorm(const ParamEntry& e, double v) const {
        double span = e.info.max_value - e.info.min_value;
        return span > 0 ? std::max(0.0, std::min(1.0, (v - e.info.min_value) / span)) : 0;
    }

    // Called with the gate held or before the plug-in runs.
    void readParams() {
        plist.clear();
        byId.clear();
        uint32_t n = xParams ? xParams->count(p) : 0;
        for (uint32_t i = 0; i < n; ++i) {
            ParamEntry e{};
            if (!xParams->get_info(p, i, &e.info)) continue;
            e.pub.index = uint32_t(plist.size());
            e.pub.id = std::to_string(e.info.id);
            e.pub.name = str(e.info.name);
            e.pub.group = str(e.info.module);
            e.pub.def = toNorm(e, e.info.default_value);
            if (e.info.flags & CLAP_PARAM_IS_STEPPED) e.pub.steps = int(std::min(1e6, e.info.max_value - e.info.min_value));
            e.pub.automatable = e.info.flags & CLAP_PARAM_IS_AUTOMATABLE;
            e.pub.readOnly = e.info.flags & CLAP_PARAM_IS_READONLY;
            e.pub.bypass = e.info.flags & CLAP_PARAM_IS_BYPASS;
            e.pub.hidden = (e.info.flags & CLAP_PARAM_IS_HIDDEN) || e.pub.name.empty();
            byId[e.info.id] = e.pub.index;
            plist.push_back(std::move(e));
        }
        pending.reset(new std::atomic<int>[plist.size() + 1]);
        for (size_t i = 0; i <= plist.size(); ++i) pending[i] = 0;
        shadow.assign(plist.size(), 0);
        Change c;
        while (toAudio.pop(c)) {}
        while (toMain.pop(c)) {}
    }

    void readPorts() {
        auto layout = [&](bool input) {
            std::vector<int> v;
            uint32_t n = xAudio ? xAudio->count(p, input) : 0;
            for (uint32_t i = 0; i < n && i < 64; ++i) {
                clap_audio_port_info_t info{};
                v.push_back(xAudio->get(p, i, input, &info) ? int(std::min(info.channel_count, 64u)) : 0);
            }
            return v;
        };
        ins.setup(layout(true), maxFrames);
        outs.setup(layout(false), maxFrames);
        auto wrap = [](BusBuffers& b) {
            std::vector<clap_audio_buffer_t> v;
            for (size_t i = 0; i < b.chans.size(); ++i) { clap_audio_buffer_t a{}; a.data32 = b.bus[i]; a.channel_count = uint32_t(b.chans[i]); v.push_back(a); }
            return v;
        };
        inBufs = wrap(ins);
        outBufs = wrap(outs);
        clap_note_port_info_t info{};
        dialects = 0;
        if (xNotes && xNotes->count(p, true) > 0 && xNotes->get(p, 0, true, &info)) dialects = info.supported_dialects;
    }
    void setupRouter() {
        auto m = modeOf(route);
        bool midi1 = dialects & CLAP_NOTE_DIALECT_MIDI, isMpe = dialects & CLAP_NOTE_DIALECT_MIDI_MPE;
        bool bends = m == VoiceRouter::Channels || m == VoiceRouter::Mono;
        viaMidi = bends || !(dialects & CLAP_NOTE_DIALECT_CLAP);
        mpe = route == "mpe" || (m == VoiceRouter::Channels && !midi1 && isMpe);
        uint32_t mask = 1;
        if (mpe) mask = 0xFFFE;                                              // channel 1 is the MPE master
        else if (m == VoiceRouter::Channels) mask = 0xFFFF & ~(1u << 9);     // 10 is drums
        else if (m == VoiceRouter::PerNote) mask = 0xFFFF;
        router.setup(m, mask, range);
        needRpn = bends || mpeOn;
    }

    // ---- events in ----
    AnyEvent* add(int frame, uint16_t type, uint32_t size) {
        if (nEvs >= kMaxEvents) return nullptr;
        auto* e = &evs[size_t(nEvs++)];
        memset(static_cast<void*>(e), 0, sizeof *e);
        e->h.size = size;
        e->h.time = uint32_t(frame);
        e->h.space_id = CLAP_CORE_EVENT_SPACE_ID;
        e->h.type = type;
        return e;
    }
    void midi(int f, int a, int b, int c) {
        if (auto* e = add(f, CLAP_EVENT_MIDI, sizeof(clap_event_midi_t))) { e->midi.data[0] = uint8_t(a); e->midi.data[1] = uint8_t(b); e->midi.data[2] = uint8_t(c); }
    }
    void noteEvent(uint16_t type, int f, int ch, int key, double vel, int32_t id) {
        if (auto* e = add(f, type, sizeof(clap_event_note_t))) { e->note.note_id = id; e->note.channel = int16_t(ch); e->note.key = int16_t(key); e->note.velocity = vel; }
    }
    void on(int f, int ch, int key, float vel, int32_t id, double) override {
        if (viaMidi) midi(f, 0x90 | ch, key, std::max(1, std::min(127, int(std::lround(vel * 127)))));
        else noteEvent(CLAP_EVENT_NOTE_ON, f, ch, key, vel, id);
    }
    void off(int f, int ch, int key, float vel, int32_t id) override {
        if (viaMidi) midi(f, 0x80 | ch, key, std::max(0, std::min(127, int(std::lround(vel * 127)))));
        else noteEvent(CLAP_EVENT_NOTE_OFF, f, ch, key, vel, id);
    }
    void choke(int f, int ch, int key, int32_t id) override {
        if (viaMidi) midi(f, 0x80 | ch, key, 0);
        else noteEvent(CLAP_EVENT_NOTE_CHOKE, f, ch, key, 0, id);
    }
    // Same sample as the note-on but after it: that is how CLAP makes the tuning
    // hold from the voice's first sample.
    void tune(int f, int ch, int key, int32_t id, double semis) override {
        auto* e = add(f, CLAP_EVENT_NOTE_EXPRESSION, sizeof(clap_event_note_expression_t));
        if (!e) return;
        e->expr.expression_id = CLAP_NOTE_EXPRESSION_TUNING;
        e->expr.note_id = id;
        e->expr.channel = int16_t(ch);
        e->expr.key = int16_t(key);
        e->expr.value = std::max(-120.0, std::min(120.0, semis));
    }
    void bend(int f, int ch, double b) override {
        if (!viaMidi) return;
        int v = bend14(b);
        midi(f, 0xE0 | ch, v & 127, v >> 7);
    }
    void cc(int f, int ch, int c, float v) override {
        if (!(dialects & (CLAP_NOTE_DIALECT_MIDI | CLAP_NOTE_DIALECT_MIDI_MPE))) return;
        int x = std::max(0, std::min(127, int(std::lround(v * 127))));
        if (c == 128) midi(f, 0xD0 | ch, x, 0); else if (c >= 0 && c < 128) midi(f, 0xB0 | ch, c, x);
    }
    void sendRange() {
        // A bend left over from another route would stay in force.
        if (centre && (dialects & CLAP_NOTE_DIALECT_MIDI)) for (int c = 0; c < 16; ++c) midi(0, 0xE0 | c, 0, 64);
        centre = false;
        if (!viaMidi && !mpeOn) return;
        int semis = int(range), cents = int(std::lround((range - semis) * 100));
        if (mpe || mpeOn) sendMpe(*this, mpeOn = mpe);
        for (int c = 0; c < 16; ++c)
            if (router.usable(c)) for (auto x : {std::pair<int, int>{101, 0}, {100, 0}, {6, semis}, {38, cents}, {101, 127}, {100, 127}}) midi(0, 0xB0 | c, x.first, x.second);
    }
    void paramEvent(int f, uint32_t i, double v) {
        if (i >= plist.size()) return;
        auto* e = add(f, CLAP_EVENT_PARAM_VALUE, sizeof(clap_event_param_value_t));
        if (!e) return;
        e->param.param_id = plist[i].info.id;
        e->param.cookie = plist[i].info.cookie;
        e->param.note_id = -1;
        e->param.port_index = e->param.channel = e->param.key = -1;
        e->param.value = toPlain(plist[i], v);
    }
    void drainParams() {
        Change c;
        while (nEvs < kMaxEvents - 1024 && toAudio.pop(c)) {
            paramEvent(0, c.index, c.value);
            if (c.index < plist.size()) pending[c.index].fetch_sub(1);
        }
    }

    clap_input_events_t inList() {
        return {this, [](const clap_input_events_t* l) { return uint32_t(static_cast<Clap*>(l->ctx)->nEvs); },
                [](const clap_input_events_t* l, uint32_t i) -> const clap_event_header_t* { auto* s = static_cast<Clap*>(l->ctx); return int(i) < s->nEvs ? &s->evs[i].h : nullptr; }};
    }
    clap_output_events_t outList() {
        return {this, [](const clap_output_events_t* l, const clap_event_header_t* h) {
            auto* s = static_cast<Clap*>(l->ctx);
            if (h->space_id == CLAP_CORE_EVENT_SPACE_ID && h->type == CLAP_EVENT_PARAM_VALUE) {
                auto* e = reinterpret_cast<const clap_event_param_value_t*>(h);
                auto it = s->byId.find(e->param_id);
                if (it != s->byId.end()) s->toMain.push({it->second, s->toNorm(s->plist[it->second], e->value)});
            }
            return true;
        }};
    }
    // Main thread, gate held.
    void flushNow() {
        if (!xParams) return;
        nEvs = 0;
        drainParams();
        auto in = inList();
        auto out = outList();
        FpGuard g;
        // While active, flush belongs to the audio thread; the gate makes us that.
        if (active) { AudioScope as; xParams->flush(p, &in, &out); }
        else xParams->flush(p, &in, &out);
        nEvs = 0;
    }

    void deactivate() {
        if (processing) { AudioScope as; p->stop_processing(p); processing = false; }
        if (active) { p->deactivate(p); active = false; }
    }
    bool activate(std::string& err) {
        if (!p->activate(p, rate, 1, uint32_t(maxFrames))) { err = "the plug-in did not accept these audio settings"; return false; }
        active = true;
        latencySamples = xLatency ? int(xLatency->get(p)) : 0;
        return true;
    }

public:
    bool open(const PluginDesc& want, std::string& err) {
        ClapModule m;
        if (!openModule(want.path, m, err)) return false;
        std::string id = want.uid;
        if (id.empty() && m.factory->get_plugin_count(m.factory) > 0) id = m.factory->get_plugin_descriptor(m.factory, 0)->id;
        host.clap_version = CLAP_VERSION;
        host.host_data = this;
        host.name = kHostName;
        host.vendor = kHostVendor;
        host.url = "https://github.com/riadassoum/maqamusic";
        host.version = kHostVersion;
        host.get_extension = getExtension;
        host.request_restart = [](const clap_host_t* h) { self(h)->wantRestart = true; };
        host.request_process = [](const clap_host_t*) {};
        host.request_callback = [](const clap_host_t* h) { self(h)->wantCallback = true; };
        p = m.factory->create_plugin(m.factory, &host, id.c_str());
        if (!p) { err = "the plug-in is not in this file"; return false; }
        describe(p->desc, want.path, d);
        if (!p->init(p)) { p->destroy(p); p = nullptr; err = "the plug-in did not start"; return false; }
        xParams = ext<clap_plugin_params_t>(CLAP_EXT_PARAMS);
        xState = ext<clap_plugin_state_t>(CLAP_EXT_STATE);
        xGui = ext<clap_plugin_gui_t>(CLAP_EXT_GUI);
        xLatency = ext<clap_plugin_latency_t>(CLAP_EXT_LATENCY);
        xTail = ext<clap_plugin_tail_t>(CLAP_EXT_TAIL);
        xTimer = ext<clap_plugin_timer_support_t>(CLAP_EXT_TIMER_SUPPORT);
        xAudio = ext<clap_plugin_audio_ports_t>(CLAP_EXT_AUDIO_PORTS);
        xNotes = ext<clap_plugin_note_ports_t>(CLAP_EXT_NOTE_PORTS);
        xRender = ext<clap_plugin_render_t>(CLAP_EXT_RENDER);
        xPreset = ext<clap_plugin_preset_load_t>(CLAP_EXT_PRESET_LOAD);
        if (!xPreset) xPreset = ext<clap_plugin_preset_load_t>(CLAP_EXT_PRESET_LOAD_COMPAT);
        evs.resize(kMaxEvents);
        readParams();
        readPorts();
        auto r = tuningRoutes();
        if (!r.empty()) route = r[0];
        if (route == "bend" && !(dialects & CLAP_NOTE_DIALECT_MIDI)) range = 48;  // the MPE default
        setupRouter();
        return true;
    }
    ~Clap() override {
        if (!p) return;
        closeEditor();
        GateLock l(gate);
        deactivate();
        p->destroy(p);
    }

    bool prepare(double sr, int frames, std::string& err) override {
        GateLock l(gate);
        deactivate();
        rate = sr;
        maxFrames = frames;
        readPorts();
        setupRouter();
        if (!activate(err)) return false;
        prepared = true;
        return true;
    }
    void release() override { GateLock l(gate); prepared = false; deactivate(); }

    void run(const ProcessData& d_) noexcept override {
        AudioScope as;
        FpGuard fp;
        if (!processing) processing = p->start_processing(p);
        nEvs = 0;
        if (needRpn) { needRpn = false; sendRange(); }
        if (resetWanted.exchange(false) && played.exchange(false)) {
            router.allOff(*this);
            p->reset(p);
        }
        drainParams();
        int pi = 0;
        auto upTo = [&](int frame) { while (pi < d_.paramCount && d_.params[pi].frame <= frame) { paramEvent(d_.params[pi].frame, d_.params[pi].index, d_.params[pi].value); ++pi; } };
        inOrder(d_, [&](const NoteEvent* n, const CcEvent* c) {
            upTo(n ? n->frame : c->frame);
            if (n) router.note(*n, *this); else router.controller(*c, *this);
        });
        upTo(d_.frames);

        clap_event_transport_t t{};
        t.header = {sizeof t, 0, CLAP_CORE_EVENT_SPACE_ID, CLAP_EVENT_TRANSPORT, 0};
        if (d_.transport) {
            auto& x = *d_.transport;
            auto beats = [](double b) { return clap_beattime(std::llround(b * double(CLAP_BEATTIME_FACTOR))); };
            t.flags = CLAP_TRANSPORT_HAS_TEMPO | CLAP_TRANSPORT_HAS_BEATS_TIMELINE | CLAP_TRANSPORT_HAS_SECONDS_TIMELINE | CLAP_TRANSPORT_HAS_TIME_SIGNATURE;
            if (x.playing) t.flags |= CLAP_TRANSPORT_IS_PLAYING;
            if (x.recording) t.flags |= CLAP_TRANSPORT_IS_RECORDING;
            if (x.looping) t.flags |= CLAP_TRANSPORT_IS_LOOP_ACTIVE;
            t.song_pos_beats = beats(x.ppqPos);
            t.song_pos_seconds = clap_sectime(std::llround(double(x.samplePos) / rate * double(CLAP_SECTIME_FACTOR)));
            t.tempo = x.bpm;
            t.loop_start_beats = beats(x.loopStartPpq);
            t.loop_end_beats = beats(x.loopEndPpq);
            t.bar_start = beats(x.barStartPpq);
            double bar = x.denominator ? 4.0 * x.numerator / x.denominator : 4;
            t.bar_number = int32_t(std::floor(x.barStartPpq / bar + 0.5));
            t.tsig_num = uint16_t(x.numerator);
            t.tsig_denom = uint16_t(x.denominator);
        }
        ins.load(d_);
        outs.clear(d_.frames);
        clap_process_t pr{};
        pr.steady_time = steady;
        pr.frames_count = uint32_t(d_.frames);
        pr.transport = d_.transport ? &t : nullptr;
        pr.audio_inputs = inBufs.data();
        pr.audio_outputs = outBufs.data();
        pr.audio_inputs_count = uint32_t(inBufs.size());
        pr.audio_outputs_count = uint32_t(outBufs.size());
        auto in = inList();
        auto out = outList();
        pr.in_events = &in;
        pr.out_events = &out;
        bool ok = processing && p->process(p, &pr) != CLAP_PROCESS_ERROR;
        steady += d_.frames;
        if (ok) outs.store(d_); else silence(d_);
    }

    int latency() const override { return latencySamples; }
    double tailSeconds() const override {
        if (!xTail) return d.instrument ? 2 : 0;
        return std::min(60.0, double(xTail->get(p)) / rate);
    }

    std::vector<ParamInfo> params() override { std::vector<ParamInfo> v; for (auto& e : plist) v.push_back(e.pub); return v; }
    double getParam(uint32_t i) override {
        if (i >= plist.size()) return 0;
        if (pending[i].load() > 0) return shadow[i];
        double v = 0;
        return xParams->get_value(p, plist[i].info.id, &v) ? toNorm(plist[i], v) : 0;
    }
    void setParam(uint32_t i, double v) override {
        if (i >= plist.size()) return;
        shadow[i] = toNorm(plist[i], toPlain(plist[i], v));
        pending[i].fetch_add(1);
        if (!toAudio.push({i, v})) {
            GateLock l(gate);
            flushNow();
            toAudio.push({i, v});
        }
        if (!audioRunning()) { GateLock l(gate); flushNow(); }
    }
    std::string paramText(uint32_t i, double v) override {
        if (i >= plist.size()) return {};
        char buf[1024] = {};
        double x = toPlain(plist[i], v);
        if (xParams->value_to_text(p, plist[i].info.id, x, buf, sizeof buf)) return fromUnknown(buf, sizeof buf);
        snprintf(buf, sizeof buf, "%g", x);
        return buf;
    }
    bool textToParam(uint32_t i, const std::string& s, double& v) override {
        if (i >= plist.size()) return false;
        double x = 0;
        if (xParams->text_to_value(p, plist[i].info.id, s.c_str(), &x) && std::isfinite(x)) { v = toNorm(plist[i], x); return true; }
        return searchText(s, plist[i].pub.steps, [&](double y) { return paramText(i, y); }, v);
    }

    // ---- presets, through the preset discovery factory ----
    struct Finder {
        Clap* c = nullptr;
        std::vector<std::string> exts;
        struct Place { uint32_t kind; std::string location; };
        std::vector<Place> places;
        std::string location;
        uint32_t kind = 0;
        bool mine = false, open = false;
        Preset cur;
        void flush() { if (open && mine && !cur.name.empty() && c->found.size() < 20000) c->found.push_back(cur); open = false; }
    };
    void readPresets() {
        if (presetsRead) return;
        presetsRead = true;
        if (!xPreset) return;
        ClapModule m;
        std::string err;
        if (!openModule(d.path, m, err)) return;
        auto* f = static_cast<const clap_preset_discovery_factory_t*>(m.entry->get_factory(CLAP_PRESET_DISCOVERY_FACTORY_ID));
        if (!f) f = static_cast<const clap_preset_discovery_factory_t*>(m.entry->get_factory(CLAP_PRESET_DISCOVERY_FACTORY_ID_COMPAT));
        if (!f) return;
        for (uint32_t i = 0; i < f->count(f); ++i) {
            auto* desc = f->get_descriptor(f, i);
            if (!desc) continue;
            Finder fd;
            fd.c = this;
            clap_preset_discovery_indexer_t ix{};
            ix.clap_version = CLAP_VERSION;
            ix.name = kHostName;
            ix.vendor = kHostVendor;
            ix.version = kHostVersion;
            ix.indexer_data = &fd;
            ix.declare_filetype = [](const clap_preset_discovery_indexer_t* x, const clap_preset_discovery_filetype_t* t) { static_cast<Finder*>(x->indexer_data)->exts.push_back(t->file_extension ? t->file_extension : ""); return true; };
            ix.declare_location = [](const clap_preset_discovery_indexer_t* x, const clap_preset_discovery_location_t* l) { static_cast<Finder*>(x->indexer_data)->places.push_back({l->kind, l->location ? l->location : ""}); return true; };
            ix.declare_soundpack = [](const clap_preset_discovery_indexer_t*, const clap_preset_discovery_soundpack_t*) { return true; };
            ix.get_extension = [](const clap_preset_discovery_indexer_t*, const char*) -> const void* { return nullptr; };
            auto* pv = f->create(f, &ix, desc->id);
            if (!pv) continue;
            if (!pv->init(pv)) { pv->destroy(pv); continue; }
            using Rx = clap_preset_discovery_metadata_receiver_t;
            Rx rx{};
            rx.receiver_data = &fd;
            rx.on_error = [](const Rx*, int32_t, const char*) {};
            rx.begin_preset = [](const Rx* r, const char* name, const char* key) {
                auto* x = static_cast<Finder*>(r->receiver_data);
                x->flush();
                x->cur = {name && *name ? str(name) : baseName(x->location), x->location, key ? key : "", x->kind};
                x->open = true;
                x->mine = false;
                return true;
            };
            rx.add_plugin_id = [](const Rx* r, const clap_universal_plugin_id_t* id) { auto* x = static_cast<Finder*>(r->receiver_data); if (id && id->id && x->c->d.uid == id->id) x->mine = true; };
            rx.set_soundpack_id = [](const Rx*, const char*) {};
            rx.set_flags = [](const Rx*, uint32_t) {};
            rx.add_creator = [](const Rx*, const char*) {};
            rx.set_description = [](const Rx*, const char*) {};
            rx.set_timestamps = [](const Rx*, clap_timestamp, clap_timestamp) {};
            rx.add_feature = [](const Rx*, const char*) {};
            rx.add_extra_info = [](const Rx*, const char*, const char*) {};
            int64_t deadline = nowMs() + 15000;  // thousands of files on a slow disk
            auto one = [&](uint32_t kind, const std::string& loc) {
                fd.kind = kind;
                fd.location = loc;
                pv->get_metadata(pv, kind, kind == CLAP_PRESET_DISCOVERY_LOCATION_PLUGIN ? nullptr : loc.c_str(), &rx);
                fd.flush();
            };
            std::function<void(const std::string&, int)> walk = [&](const std::string& path, int depth) {
                if (nowMs() > deadline || depth > 12) return;
                auto st = statPath(path);
                if (st.dir) { for (auto& s : listDir(path)) walk(s, depth + 1); return; }
                if (!st.exists) return;
                for (auto& x : fd.exts) if (x.empty() || endsWithNoCase(path, ("." + x).c_str())) { one(CLAP_PRESET_DISCOVERY_LOCATION_FILE, path); return; }
            };
            for (auto& pl : fd.places) {
                if (pl.kind == CLAP_PRESET_DISCOVERY_LOCATION_PLUGIN) one(pl.kind, "");
                else walk(pl.location, 0);
            }
            pv->destroy(pv);
        }
    }
    std::vector<std::string> presets() override { readPresets(); std::vector<std::string> v; for (auto& x : found) v.push_back(x.name); return v; }
    int currentPreset() override { return preset; }
    bool loadPreset(int i) override {
        readPresets();
        if (i < 0 || i >= int(found.size()) || !xPreset) return false;
        auto& x = found[size_t(i)];
        bool plug = x.kind == CLAP_PRESET_DISCOVERY_LOCATION_PLUGIN;
        if (!xPreset->from_location(p, x.kind, plug ? nullptr : x.location.c_str(), x.key.empty() ? nullptr : x.key.c_str())) return false;
        preset = i;
        needRpn = viaMidi;
        emit(PluginEvent::ParamsChanged);
        return true;
    }

    bool saveState(std::vector<uint8_t>& out) override {
        out.clear();
        if (!xState) return false;
        // Values still on their way to the audio thread belong in the state too.
        if (!toAudio.empty()) { GateLock l(gate); flushNow(); }
        clap_ostream_t s{&out, [](const clap_ostream_t* o, const void* b, uint64_t n) -> int64_t { auto* v = static_cast<std::vector<uint8_t>*>(o->ctx); v->insert(v->end(), static_cast<const uint8_t*>(b), static_cast<const uint8_t*>(b) + n); return int64_t(n); }};
        return xState->save(p, &s);
    }
    bool loadState(const uint8_t* data, size_t n) override {
        if (!xState) return false;
        struct Src { const uint8_t* p; size_t n; } src{data, n};
        clap_istream_t s{&src, [](const clap_istream_t* i, void* b, uint64_t want) -> int64_t { auto* x = static_cast<Src*>(i->ctx); size_t k = size_t(std::min<uint64_t>(want, x->n)); memcpy(b, x->p, k); x->p += k; x->n -= k; return int64_t(k); }};
        if (!toAudio.empty()) { GateLock l(gate); flushNow(); }  // older edits must not land on top
        bool ok = xState->load(p, &s);
        needRpn = viaMidi;  // a new sound may reset the range
        emit(PluginEvent::ParamsChanged);
        return ok;
    }

    // ---- window ----
    bool hasEditor() override {
#ifdef _WIN32
        return xGui && (xGui->is_api_supported(p, CLAP_WINDOW_API_WIN32, false) || xGui->is_api_supported(p, CLAP_WINDOW_API_WIN32, true));
#else
        return false;
#endif
    }
    bool openEditor(const std::string& title) override {
        if (!hasEditor()) return false;
        if (guiMade) { if (win) win->show(); else xGui->show(p); return true; }
        floating = !xGui->is_api_supported(p, CLAP_WINDOW_API_WIN32, false);
        if (!xGui->create(p, CLAP_WINDOW_API_WIN32, floating)) return false;
        guiMade = true;
        if (floating) { xGui->suggest_title(p, title.c_str()); return xGui->show(p); }
        bool resize = xGui->can_resize(p);
        win = EditorWindow::create(title, 600, 400, resize);
        if (!win) { closeEditor(); return false; }
        xGui->set_scale(p, win->scale());
        uint32_t w = 600, h = 400;
        if (xGui->get_size(p, &w, &h)) win->setClientSize(int(w), int(h));
        win->onClose = [this] { closeEditor(); emit(PluginEvent::EditorClosed); };
        if (resize) {
            win->onSizing = [this](int& a, int& b) { uint32_t x = uint32_t(a), y = uint32_t(b); if (xGui->adjust_size(p, &x, &y)) { a = int(x); b = int(y); } };
            win->onSized = [this](int a, int b) { xGui->set_size(p, uint32_t(a), uint32_t(b)); };
        }
        clap_window_t w32{};
        w32.api = CLAP_WINDOW_API_WIN32;
        w32.ptr = win->handle();
        if (!xGui->set_parent(p, &w32)) { closeEditor(); return false; }
        xGui->show(p);
        win->show();
        return true;
    }
    void closeEditor() override {
        if (guiMade) { guiMade = false; if (win) xGui->hide(p); xGui->destroy(p); }
        win.reset();
    }

    std::string microtuning() const override { return microtuningOf(route); }
    std::vector<std::string> tuningRoutes() override {
        std::vector<std::string> v;
        if (!dialects) return v;
        if (dialects & CLAP_NOTE_DIALECT_CLAP) v.push_back("expression");
        if (dialects & (CLAP_NOTE_DIALECT_MIDI | CLAP_NOTE_DIALECT_MIDI_MPE)) { v.push_back("bend"); v.push_back("mpe"); }
        if (dialects & CLAP_NOTE_DIALECT_MIDI) v.push_back("mono");
        v.push_back("none");
        return v;
    }
    std::string tuning() const override { return route; }
    bool setTuning(const std::string& r) override {
        auto ok = tuningRoutes();
        if (std::find(ok.begin(), ok.end(), r) == ok.end()) return false;
        GateLock l(gate);
        if (r == "mpe") range = kMpeRange; else if (route == "mpe") range = 2;
        route = r;
        d.tuningVerified = false;
        setupRouter();
        needRpn = centre = true;
        return true;
    }
    double bendRange() const override { return range; }
    void setBendRange(double r) override { GateLock l(gate); range = std::max(1.0, std::min(96.0, r)); setupRouter(); }
    void setOffline(bool on) override { rendering = on; if (xRender) xRender->set(p, on ? CLAP_RENDER_OFFLINE : CLAP_RENDER_REALTIME); }

    void onIdle() override {
        if (wantCallback.exchange(false)) p->on_main_thread(p);
        if (xTimer && !timers.empty()) {
            int64_t now = nowMs();
            std::vector<clap_id> due;  // a timer may unregister itself or others
            for (auto& t : timers) if (t.second.second <= now) { t.second.second = now + t.second.first; due.push_back(t.first); }
            for (auto id : due) if (timers.count(id)) xTimer->on_timer(p, id);
        }
        if (uint64_t s = wantSize.exchange(0)) if (win) win->setClientSize(int(s >> 32), int(uint32_t(s)));
        if (guiGone.exchange(false) && guiMade) { closeEditor(); emit(PluginEvent::EditorClosed); }
        if (wantRescan.exchange(false)) {
            GateLock l(gate);
            flushNow();
            readParams();
            emit(PluginEvent::ParamsChanged);
        }
        if (wantDirty.exchange(false)) emit(PluginEvent::StateDirty);
        if (wantRestart.exchange(false) && active) {
            GateLock l(gate);
            deactivate();
            std::string err;
            readPorts();
            setupRouter();
            if (!activate(err)) logLine("%s: restart failed", d.name.c_str());
            emit(PluginEvent::LatencyChanged);
        }
        if (wantLatency.exchange(false) && xLatency) { latencySamples = int(xLatency->get(p)); emit(PluginEvent::LatencyChanged); }
        if ((wantFlush.exchange(false) || !toAudio.empty()) && !audioRunning()) { GateLock l(gate); flushNow(); }
        Change c;
        while (toMain.pop(c)) { PluginEvent e; e.type = PluginEvent::ParamEdited; e.index = c.index; e.value = c.value; emit(std::move(e)); }
    }
};

}  // namespace

std::unique_ptr<IPlugin> createClap(const PluginDesc& d, std::string& err) {
    auto p = std::make_unique<Clap>();
    if (!p->open(d, err)) return nullptr;
    p->applyTuning(d);
    return p;
}

bool probeClap(const std::string& path, std::vector<PluginDesc>& out, std::string& err) {
    ClapModule m;
    if (!openModule(path, m, err)) return false;
    for (uint32_t i = 0; i < m.factory->get_plugin_count(m.factory); ++i)
        if (auto* c = m.factory->get_plugin_descriptor(m.factory, i)) { PluginDesc d; describe(c, path, d); out.push_back(d); }
    if (out.empty()) err = "the file contains no plug-in";
    return !out.empty();
}

}  // namespace mq::host
