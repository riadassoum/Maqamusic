// VST 2 test plug-in, see synth.h.
#include "synth.h"
#include "host/vst2abi.h"
using namespace mq::vst2;

#ifndef MQT_UID
#define MQT_UID 0x4D515431
#endif

struct Plug {
    vst_effect_t fx{};
    HostCallback host = nullptr;
    Synth s;
    vst_event_midi_t ev[2048];
    int n = 0, program = 0;
    char chunk[64];
    vst_rect_t rect{};
#ifdef _WIN32
    Gui gui;
#endif
};
static Plug* P(vst_effect_t* e) { return static_cast<Plug*>(e->effect_internal); }

static void __cdecl setParam(vst_effect_t* e, uint32_t i, float v) { if (i < uint32_t(Synth::kParams)) P(e)->s.param(int(i)) = v; }
static float __cdecl getParam(vst_effect_t* e, uint32_t i) { return i < uint32_t(Synth::kParams) ? float(P(e)->s.param(int(i))) : 0; }

static void __cdecl process(vst_effect_t* e, const float* const* in, float** out, int32_t frames) {
    auto* p = P(e);
    int at = 0;
    for (int i = 0; i < p->n; ++i) {
        int f = p->ev[i].event.offset;
        if (f > at) { p->s.render(in, out, at, f); at = f; }
        auto* d = reinterpret_cast<uint8_t*>(p->ev[i].midi.data);
        if ((kFlags & kNoteOn) && (d[0] & 0xF0) == 0x90 && d[2]) p->s.on(d[0] & 15, d[1], d[2] / 127.0, -1, p->ev[i].midi.tune);
        else p->s.midi(d);
    }
    p->n = 0;
    p->s.render(in, out, at, frames);
}

static intptr_t __cdecl control(vst_effect_t* e, int32_t op, int32_t index, intptr_t value, void* ptr, float opt) {
    auto* p = P(e);
    char* text = static_cast<char*>(ptr);
    switch (op) {
    case VST_EFFECT_OPCODE_DESTROY: delete p; return 1;
    case VST_EFFECT_OPCODE_SET_SAMPLE_RATE: p->s.rate = opt; return 1;
    case VST_EFFECT_OPCODE_SUSPEND: if (!value) p->s.reset(); return 1;
    case VST_EFFECT_OPCODE_PARAM_NAME: if (index < Synth::kParams) strcpy(text, Synth::name(index)); return 1;
    case VST_EFFECT_OPCODE_PARAM_VALUE_TO_STRING: if (index < Synth::kParams) Synth::show(index, p->s.param(index), text, 32); return 1;
    case VST_EFFECT_OPCODE_PARAM_IS_AUTOMATABLE: return 1;
    case VST_EFFECT_OPCODE_PROGRAM_SET: if (value >= 0 && value < 3) { p->program = int(value); p->s.program(p->program); } return 1;
    case VST_EFFECT_OPCODE_PROGRAM_GET: return p->program;
    case VST_EFFECT_OPCODE_PROGRAM_GET_NAME: strcpy(text, kPrograms[p->program]); return 1;
    case kPlugProgramNameIndexed: if (index < 0 || index > 2) return 0; strcpy(text, kPrograms[index]); return 1;
    case VST_EFFECT_OPCODE_GET_CHUNK_DATA: { double d[3] = {p->s.volume, p->s.mode, double(p->program)}; memcpy(p->chunk, d, sizeof d); *static_cast<void**>(ptr) = p->chunk; return sizeof d; }
    case VST_EFFECT_OPCODE_SET_CHUNK_DATA: { double d[3]; if (value != sizeof d) return 0; memcpy(d, ptr, sizeof d); p->s.volume = d[0]; p->s.mode = d[1]; p->program = int(d[2]); return 1; }
    case VST_EFFECT_OPCODE_EVENT: {
        auto* l = static_cast<EventList*>(ptr);
        for (int i = 0; i < l->count && p->n < 2048; ++i) if (l->events[i]->type == VST_EVENT_TYPE_MIDI) p->ev[p->n++] = *reinterpret_cast<vst_event_midi_t*>(l->events[i]);
        return 1;
    }
    case VST_EFFECT_OPCODE_EFFECT_NAME: case VST_EFFECT_OPCODE_PRODUCT_NAME: strcpy(text, MQT_NAME " VST2"); return 1;
    case VST_EFFECT_OPCODE_VENDOR_NAME: strcpy(text, "Maqamusic tests"); return 1;
    case VST_EFFECT_OPCODE_VENDOR_VERSION: return 1000;
    case VST_EFFECT_OPCODE_CATEGORY: return kInstrument ? VST_EFFECT_CATEGORY_INSTRUMENT : VST_EFFECT_CATEGORY_EFFECT;
    case VST_EFFECT_OPCODE_VST_VERSION: return 2400;
    case VST_EFFECT_OPCODE_SUPPORTS: return kInstrument && text && !strcmp(text, "receiveVstMidiEvent");
#ifdef _WIN32
    case VST_EFFECT_OPCODE_EDITOR_GET_RECT: p->rect.right = int16_t(p->gui.w); p->rect.bottom = int16_t(p->gui.ht); *static_cast<vst_rect_t**>(ptr) = &p->rect; return 1;
    case VST_EFFECT_OPCODE_EDITOR_OPEN: return p->gui.open(ptr);
    case VST_EFFECT_OPCODE_EDITOR_CLOSE: p->gui.close(); return 1;
#endif
    }
    return 0;
}

extern "C"
#ifndef _WIN32
__attribute__((visibility("default")))
#endif
vst_effect_t* __cdecl VSTPluginMain(HostCallback host) {
    if (host(nullptr, VST_HOST_OPCODE_VST_VERSION, 0, 0, nullptr, 0) < 2) return nullptr;
    onLoad();
    auto* p = new Plug;
    p->host = host;
    auto& e = p->fx;
    e.magic_number = VST_MAGICNUMBER;
    e.control = control;
    e.set_parameter = setParam;
    e.get_parameter = getParam;
    e.num_programs = 3;
    e.num_params = Synth::kParams;
    e.num_inputs = kInstrument ? 0 : 2;
    e.num_outputs = 2;
    e.flags = VST_EFFECT_FLAG_SUPPORTS_FLOAT | (kInstrument ? VST_EFFECT_FLAG_INSTRUMENT : 0);
#ifndef MQT_NO_CHUNK
    e.flags |= VST_EFFECT_FLAG_CHUNKS;
#endif
#ifdef _WIN32
    e.flags |= VST_EFFECT_FLAG_EDITOR;
#endif
    e.delay = kLatency;
    e.input_output_ratio = 1;
    e.effect_internal = p;
    e.unique_id = MQT_UID;
    e.version = 1000;
    e.process_float = process;
    return &e;
}
