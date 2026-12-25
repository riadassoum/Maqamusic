// CLAP test plug-in, see synth.h. It also checks the host: "Broken rules" counts
// calls that came on the wrong thread.
#include <clap/clap.h>
#include <atomic>
#include <cstdlib>
#include "synth.h"

namespace {
const char* const kFeatInst[] = {CLAP_PLUGIN_FEATURE_INSTRUMENT, CLAP_PLUGIN_FEATURE_STEREO, nullptr};
const char* const kFeatFx[] = {CLAP_PLUGIN_FEATURE_AUDIO_EFFECT, CLAP_PLUGIN_FEATURE_STEREO, nullptr};
const clap_plugin_descriptor_t kDesc = {CLAP_VERSION_INIT, "org.maqamusic.test." MQT_NAME, MQT_NAME " CLAP", "Maqamusic tests", "", "", "", "1.0", "", kInstrument ? kFeatInst : kFeatFx};
constexpr int kExtra = Synth::kParams;  // index of the read-only counters
constexpr clap_id kIdBase = 100;

struct Plug {
    clap_plugin_t p{};
    const clap_host_t* host = nullptr;
    const clap_host_thread_check_t* check = nullptr;
    const clap_host_timer_support_t* timer = nullptr;
    Synth s;
    std::atomic<int> broken{0}, ticks{0};
    clap_id timerId = 0;
#ifdef _WIN32
    Gui gui;
#endif
    void wantMain() { if (check && !check->is_main_thread(host)) ++broken; }
    void wantAudio() { if (check && !check->is_audio_thread(host)) ++broken; }
};
Plug* P(const clap_plugin_t* p) { return static_cast<Plug*>(p->plugin_data); }

void event(Plug* p, const clap_event_header_t* h) {
    if (h->space_id != CLAP_CORE_EVENT_SPACE_ID) return;
    if (h->type == CLAP_EVENT_NOTE_ON || h->type == CLAP_EVENT_NOTE_OFF || h->type == CLAP_EVENT_NOTE_CHOKE) {
        auto* n = reinterpret_cast<const clap_event_note_t*>(h);
        if (h->type == CLAP_EVENT_NOTE_ON) p->s.on(n->channel, n->key, n->velocity, n->note_id, 0); else p->s.off(n->channel, n->key, n->note_id);
    } else if (h->type == CLAP_EVENT_NOTE_EXPRESSION) {
        auto* n = reinterpret_cast<const clap_event_note_expression_t*>(h);
        if (n->expression_id == CLAP_NOTE_EXPRESSION_TUNING) p->s.tune(n->channel, n->key, n->note_id, n->value);
    } else if (h->type == CLAP_EVENT_MIDI) p->s.midi(reinterpret_cast<const clap_event_midi_t*>(h)->data);
    else if (h->type == CLAP_EVENT_PARAM_VALUE) {
        auto* n = reinterpret_cast<const clap_event_param_value_t*>(h);
        int i = int(n->param_id - kIdBase);
        if (i >= 0 && i < Synth::kParams) p->s.param(i) = i == 1 ? n->value / 2 : n->value;
    }
}

const clap_plugin_params_t kParamsExt = {
    [](const clap_plugin_t*) -> uint32_t { return uint32_t(Synth::kParams + 2); },
    [](const clap_plugin_t*, uint32_t i, clap_param_info_t* o) {
        if (i > uint32_t(kExtra) + 1) return false;
        *o = {};
        o->id = kIdBase + i;
        o->max_value = i == 1 ? 2 : int(i) >= kExtra ? 1e6 : 1;
        o->default_value = i == 0 ? 0.5 : 0;
        o->flags = int(i) >= kExtra ? uint32_t(CLAP_PARAM_IS_READONLY) : uint32_t(CLAP_PARAM_IS_AUTOMATABLE) | (i == 1 ? uint32_t(CLAP_PARAM_IS_STEPPED) : 0u);
        strcpy(o->name, int(i) == kExtra ? "Broken rules" : int(i) == kExtra + 1 ? "Timer ticks" : Synth::name(int(i)));
        return true;
    },
    [](const clap_plugin_t* c, clap_id id, double* v) {
        auto* p = P(c);
        p->wantMain();
        int i = int(id - kIdBase);
        *v = i == kExtra ? p->broken.load() : i == kExtra + 1 ? p->ticks.load() : i == 1 ? p->s.mode * 2 : p->s.param(i);
        return true;
    },
    [](const clap_plugin_t*, clap_id id, double v, char* b, uint32_t n) {
        int i = int(id - kIdBase);
        if (i >= kExtra) snprintf(b, n, "%g", v); else Synth::show(i, i == 1 ? v / 2 : v, b, n);
        return true;
    },
    [](const clap_plugin_t*, clap_id, const char*, double*) { return false; },
    [](const clap_plugin_t* c, const clap_input_events_t* in, const clap_output_events_t*) { for (uint32_t i = 0; i < in->size(in); ++i) event(P(c), in->get(in, i)); }};

const clap_plugin_audio_ports_t kAudio = {
    [](const clap_plugin_t*, bool input) -> uint32_t { return input && kInstrument ? 0 : 1; },
    [](const clap_plugin_t*, uint32_t i, bool, clap_audio_port_info_t* o) { if (i) return false; *o = {}; o->channel_count = 2; o->flags = CLAP_AUDIO_PORT_IS_MAIN; o->port_type = CLAP_PORT_STEREO; o->in_place_pair = CLAP_INVALID_ID; return true; }};
const clap_plugin_note_ports_t kNotes = {
    [](const clap_plugin_t*, bool input) -> uint32_t { return input ? 1 : 0; },
    [](const clap_plugin_t*, uint32_t i, bool, clap_note_port_info_t* o) {
        if (i) return false;
        *o = {};
        o->supported_dialects = CLAP_NOTE_DIALECT_CLAP | ((kFlags & (kBend | kGlobalBend)) ? uint32_t(CLAP_NOTE_DIALECT_MIDI) : 0u);
        o->preferred_dialect = CLAP_NOTE_DIALECT_CLAP;
        return true;
    }};
const clap_plugin_state_t kState = {
    [](const clap_plugin_t* c, const clap_ostream_t* o) { double d[2] = {P(c)->s.volume, P(c)->s.mode}; return o->write(o, d, sizeof d) == sizeof d; },
    [](const clap_plugin_t* c, const clap_istream_t* i) { double d[2]; if (i->read(i, d, sizeof d) != sizeof d) return false; P(c)->s.volume = d[0]; P(c)->s.mode = d[1]; return true; }};
const clap_plugin_latency_t kLat = {[](const clap_plugin_t*) -> uint32_t { return uint32_t(kLatency); }};
const clap_plugin_timer_support_t kTimer = {[](const clap_plugin_t* c, clap_id) { P(c)->wantMain(); ++P(c)->ticks; }};
#ifdef _WIN32
const clap_plugin_gui_t kGui = {
    [](const clap_plugin_t*, const char* api, bool f) { return !f && !strcmp(api, CLAP_WINDOW_API_WIN32); },
    [](const clap_plugin_t*, const char** api, bool* f) { *api = CLAP_WINDOW_API_WIN32; *f = false; return true; },
    [](const clap_plugin_t*, const char*, bool) { return true; },
    [](const clap_plugin_t* c) { P(c)->gui.close(); },
    [](const clap_plugin_t*, double) { return true; },
    [](const clap_plugin_t* c, uint32_t* w, uint32_t* h) { *w = uint32_t(P(c)->gui.w); *h = uint32_t(P(c)->gui.ht); return true; },
    [](const clap_plugin_t*) { return true; },
    [](const clap_plugin_t*, clap_gui_resize_hints_t*) { return false; },
    [](const clap_plugin_t*, uint32_t*, uint32_t*) { return true; },
    [](const clap_plugin_t* c, uint32_t w, uint32_t h) { P(c)->gui.size(int(w), int(h)); return true; },
    [](const clap_plugin_t* c, const clap_window_t* w) { return P(c)->gui.open(w->win32); },
    [](const clap_plugin_t*, const clap_window_t*) { return false; },
    [](const clap_plugin_t*, const char*) {},
    [](const clap_plugin_t*) { return true; },
    [](const clap_plugin_t*) { return true; }};
#endif

const clap_plugin_t* make(const clap_plugin_factory_t*, const clap_host_t* host, const char* id) {
    if (strcmp(id, kDesc.id)) return nullptr;
    onLoad();
    auto* p = new Plug;
    p->host = host;
    auto& c = p->p;
    c.desc = &kDesc;
    c.plugin_data = p;
    c.init = [](const clap_plugin_t* c) {
        auto* p = P(c);
        p->check = static_cast<const clap_host_thread_check_t*>(p->host->get_extension(p->host, CLAP_EXT_THREAD_CHECK));
        p->timer = static_cast<const clap_host_timer_support_t*>(p->host->get_extension(p->host, CLAP_EXT_TIMER_SUPPORT));
        if (p->timer) p->timer->register_timer(p->host, 20, &p->timerId);
        p->wantMain();
        return true;
    };
    c.destroy = [](const clap_plugin_t* c) { P(c)->wantMain(); delete P(c); };
    c.activate = [](const clap_plugin_t* c, double r, uint32_t, uint32_t) { P(c)->wantMain(); P(c)->s.rate = r; return true; };
    c.deactivate = [](const clap_plugin_t* c) { P(c)->wantMain(); P(c)->s.reset(); };
    c.start_processing = [](const clap_plugin_t* c) { P(c)->wantAudio(); return true; };
    c.stop_processing = [](const clap_plugin_t* c) { P(c)->wantAudio(); };
    c.reset = [](const clap_plugin_t* c) { P(c)->wantAudio(); P(c)->s.reset(); };
    c.process = [](const clap_plugin_t* c, const clap_process_t* pr) -> clap_process_status {
        auto* p = P(c);
        p->wantAudio();
        const float* in[2] = {};
        if (pr->audio_inputs_count) { in[0] = pr->audio_inputs[0].data32[0]; in[1] = pr->audio_inputs[0].data32[1]; }
        float* out[2] = {pr->audio_outputs[0].data32[0], pr->audio_outputs[0].data32[1]};
        int at = 0;
        uint32_t last = 0;
        for (uint32_t i = 0; i < pr->in_events->size(pr->in_events); ++i) {
            auto* h = pr->in_events->get(pr->in_events, i);
            if (h->time < last || h->time >= pr->frames_count) ++p->broken;
            last = h->time;
            if (int(h->time) > at) { p->s.render(in, out, at, int(h->time)); at = int(h->time); }
            event(p, h);
        }
        p->s.render(in, out, at, int(pr->frames_count));
        return CLAP_PROCESS_CONTINUE;
    };
    c.get_extension = [](const clap_plugin_t*, const char* id) -> const void* {
        if (!strcmp(id, CLAP_EXT_PARAMS)) return &kParamsExt;
        if (!strcmp(id, CLAP_EXT_AUDIO_PORTS)) return &kAudio;
        if (!strcmp(id, CLAP_EXT_NOTE_PORTS)) return kInstrument ? &kNotes : nullptr;
        if (!strcmp(id, CLAP_EXT_STATE)) return &kState;
        if (!strcmp(id, CLAP_EXT_LATENCY)) return &kLat;
        if (!strcmp(id, CLAP_EXT_TIMER_SUPPORT)) return &kTimer;
#ifdef _WIN32
        if (!strcmp(id, CLAP_EXT_GUI)) return &kGui;
#endif
        return nullptr;
    };
    c.on_main_thread = [](const clap_plugin_t*) {};
    return &c;
}
const clap_plugin_factory_t kFactory = {
    [](const clap_plugin_factory_t*) -> uint32_t { return 1; },
    [](const clap_plugin_factory_t*, uint32_t) { return &kDesc; }, make};
}  // namespace

extern "C" CLAP_EXPORT const clap_plugin_entry_t clap_entry = {
    CLAP_VERSION_INIT, [](const char*) { return true; }, [] {},
    [](const char* id) -> const void* { return !strcmp(id, CLAP_PLUGIN_FACTORY_ID) ? &kFactory : nullptr; }};
