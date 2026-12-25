// VST3 test plug-in, see synth.h. One class plays component and controller; as
// two separate objects each refuses the other's interfaces.
#include <atomic>
#include <thread>
#include "host/vst3com.h"
#include "synth.h"
using namespace mq::host::v3;
using namespace Steinberg::Vst;

#ifndef MQT_UID
#define MQT_UID 0x54455354
#endif
static const FUID kCompId(0x4D415141, 0x4D555349, MQT_UID, 1), kCtrlId(0x4D415141, 0x4D555349, MQT_UID, 2);
enum : ParamID { kProgram = 50, kMessages = 60, kWrongThread = 61, kBendBase = 1000, kCcBase = 2000 };
constexpr bool kAnyBend = kFlags & (kBend | kGlobalBend);

static void put(String128 out, const std::string& s) { auto u = mq::host::toUtf16(s); u.resize(127); memcpy(out, u.c_str(), 256); }

class Both final : public IComponent, public IAudioProcessor, public IEditController, public IMidiMapping, public INoteExpressionController, public IUnitInfo, public IConnectionPoint {
    const bool comp, ctrl;
    Synth s;
    double program = 0;
    double messages = 0, wrong = 0;
    IPtr<IComponentHandler> handler;
    IPtr<IConnectionPoint> peer;
    IPtr<IHostApplication> host;
    std::thread::id mainId;

public:
    Both(bool a, bool b) : comp(a), ctrl(b) {}
    virtual ~Both() = default;
    MQ_REFCOUNTED
    tresult PLUGIN_API queryInterface(const TUID iid, void** obj) override {
        if (comp) { MQ_IFACE(IComponent) MQ_IFACE(IAudioProcessor) }
        if (ctrl) {
            MQ_IFACE(IEditController) MQ_IFACE(IUnitInfo)
            if (kAnyBend) MQ_IFACE(IMidiMapping)
            if (kFlags & kExpression) MQ_IFACE(INoteExpressionController)
        }
        MQ_IFACE(Steinberg::Vst::IConnectionPoint)
        if (same(iid, INLINE_UID_OF(IPluginBase)) || same(iid, INLINE_UID_OF(FUnknown))) { addRef(); *obj = static_cast<IComponent*>(this); return kResultOk; }
        *obj = nullptr;
        return kNoInterface;
    }
    // IPluginBase
    tresult PLUGIN_API initialize(FUnknown* h) override { host = MQ_QUERY(IHostApplication, h); mainId = std::this_thread::get_id(); return kResultOk; }
    tresult PLUGIN_API terminate() override { handler.reset(); peer.reset(); host.reset(); return kResultOk; }
    // IConnectionPoint
    tresult PLUGIN_API connect(IConnectionPoint* o) override { peer = IPtr<IConnectionPoint>(o); return kResultOk; }
    tresult PLUGIN_API disconnect(IConnectionPoint*) override { peer.reset(); return kResultOk; }
    tresult PLUGIN_API notify(IMessage* m) override {
        int64 v = 0;
        if (strcmp(m->getMessageID(), "hello") || m->getAttributes()->getInt("n", v) != kResultOk || v != 7) return kResultFalse;
        messages += 1;
        if (std::this_thread::get_id() != mainId) wrong += 1;
        return kResultOk;
    }
    // IComponent
    tresult PLUGIN_API getControllerClassId(TUID id) override { if (kFlags & kSingle) return kResultFalse; kCtrlId.toTUID(id); return kResultOk; }
    tresult PLUGIN_API setIoMode(IoMode) override { return kNotImplemented; }
    int32 PLUGIN_API getBusCount(MediaType t, BusDirection d) override { return t == kAudio ? (d == kOutput || !kInstrument) : d == kInput && kInstrument; }
    tresult PLUGIN_API getBusInfo(MediaType t, BusDirection d, int32 i, BusInfo& b) override {
        if (i >= getBusCount(t, d)) return kInvalidArgument;
        b = {};
        b.mediaType = t;
        b.direction = d;
        b.channelCount = t == kAudio ? 2 : 16;
        b.flags = BusInfo::kDefaultActive;
        put(b.name, "Main");
        return kResultOk;
    }
    tresult PLUGIN_API getRoutingInfo(RoutingInfo&, RoutingInfo&) override { return kNotImplemented; }
    tresult PLUGIN_API activateBus(MediaType, BusDirection, int32, TBool) override { return kResultOk; }
    tresult PLUGIN_API setActive(TBool on) override { if (!on) s.reset(); return kResultOk; }
    // Shared by component and controller, told apart by their role.
    tresult PLUGIN_API setState(IBStream* st) override {
        if (!comp) { double x; int32 n; return st->read(&x, 8, &n) == kResultOk && n == 8 && x == 42 ? kResultOk : kResultFalse; }
        return setComponentState(st);
    }
    tresult PLUGIN_API getState(IBStream* st) override {
        if (!comp) { double x = 42; return st->write(&x, 8, nullptr); }
        double d[3] = {s.volume, s.mode, program};
        return st->write(d, sizeof d, nullptr);
    }
    tresult PLUGIN_API setComponentState(IBStream* st) override {
        double d[3];
        int32 n = 0;
        if (st->read(d, sizeof d, &n) != kResultOk || n != sizeof d) return kResultFalse;
        s.volume = d[0];
        s.mode = d[1];
        program = d[2];
        return kResultOk;
    }
    // IAudioProcessor
    tresult PLUGIN_API setBusArrangements(SpeakerArrangement* in, int32 ni, SpeakerArrangement* out, int32 no) override {
        if (!in || !out) crashNow();  // some real ones do
        return ni == getBusCount(kAudio, kInput) && no == 1 && out[0] == SpeakerArr::kStereo && (!ni || in[0] == SpeakerArr::kStereo) ? kResultTrue : kResultFalse;
    }
    tresult PLUGIN_API getBusArrangement(BusDirection, int32, SpeakerArrangement& a) override { a = SpeakerArr::kStereo; return kResultOk; }
    tresult PLUGIN_API canProcessSampleSize(int32 z) override { return z == kSample32 ? kResultTrue : kResultFalse; }
    uint32 PLUGIN_API getLatencySamples() override { return kLatency ? (s.mode > 0.75 ? 512 : 256) : 0; }
    tresult PLUGIN_API setupProcessing(ProcessSetup& p) override { s.rate = p.sampleRate; return kResultOk; }
    tresult PLUGIN_API setProcessing(TBool on) override {
        if (on && host && peer) {
            // On purpose from another thread, as real plug-ins do.
            std::thread([this] {
                IMessage* m = nullptr;
                TUID id;
                memcpy(id, INLINE_UID_OF(IMessage), 16);
                if (host->createInstance(id, id, reinterpret_cast<void**>(&m)) != kResultOk) return;
                m->setMessageID("hello");
                m->getAttributes()->setInt("n", 7);
                peer->notify(m);
                m->release();
            }).join();
        }
        return kResultOk;
    }
    uint32 PLUGIN_API getTailSamples() override { return 0; }
    void change(ParamID id, double v) {
        if (id == kProgram) { program = v; s.program(int(v * 2 + 0.5)); }
        else if (id >= kBendBase && id < kBendBase + 16) s.wheel(int(id - kBendBase), v * 2 - 1);
        else if (id >= kCcBase && id < kCcBase + 2048) { uint8_t m[] = {uint8_t(0xB0 | (id - kCcBase) >> 7), uint8_t((id - kCcBase) & 127), uint8_t(v * 127 + 0.5)}; s.midi(m); }
        else if (id < ParamID(Synth::kParams)) s.param(int(id)) = v;
    }
    tresult PLUGIN_API process(Steinberg::Vst::ProcessData& d) override {
        float* out[2] = {};
        const float* in[2] = {};
        if (d.numSamples) {
            out[0] = d.outputs[0].channelBuffers32[0];
            out[1] = d.outputs[0].channelBuffers32[1];
            if (d.numInputs) { in[0] = d.inputs[0].channelBuffers32[0]; in[1] = d.inputs[0].channelBuffers32[1]; }
        }
        int at = 0;
        int32 ev = 0, nEv = d.inputEvents ? d.inputEvents->getEventCount() : 0;
        // Sample accurate: parameters first, then events, at every offset in use.
        for (;;) {
            int next = d.numSamples;
            auto each = [&](auto f) {
                for (int32 q = 0; d.inputParameterChanges && q < d.inputParameterChanges->getParameterCount(); ++q) {
                    auto* x = d.inputParameterChanges->getParameterData(q);
                    for (int32 k = 0; k < x->getPointCount(); ++k) { int32 o; ParamValue v; x->getPoint(k, o, v); f(x->getParameterId(), int(o), v); }
                }
            };
            each([&](ParamID id, int o, double v) { if (o == at) change(id, v); });
            Event e;
            for (; ev < nEv && d.inputEvents->getEvent(ev, e) == kResultOk && e.sampleOffset <= at; ++ev) {
                if (e.type == Event::kNoteOnEvent) s.on(e.noteOn.channel, e.noteOn.pitch, e.noteOn.velocity, e.noteOn.noteId, e.noteOn.tuning);
                else if (e.type == Event::kNoteOffEvent) s.off(e.noteOff.channel, e.noteOff.pitch, e.noteOff.noteId);
                else if (e.type == Event::kNoteExpressionValueEvent && e.noteExpressionValue.typeId == kTuningTypeID) s.tune(-1, -1, e.noteExpressionValue.noteId, (e.noteExpressionValue.value - 0.5) * 240);
            }
            if (ev < nEv) next = std::min(next, int(e.sampleOffset));
            each([&](ParamID, int o, double) { if (o > at) next = std::min(next, o); });
            if (next <= at) break;
            s.render(in, out, at, next);
            at = next;
        }
        return kResultOk;
    }
    // IEditController
    static constexpr int kFixed = Synth::kParams + 3;
    int32 PLUGIN_API getParameterCount() override { return kFixed + (kAnyBend ? 16 : 0); }
    tresult PLUGIN_API getParameterInfo(int32 i, ParameterInfo& p) override {
        if (i < 0 || i >= getParameterCount()) return kInvalidArgument;
        p = {};
        p.flags = ParameterInfo::kCanAutomate;
        if (i < Synth::kParams) { p.id = ParamID(i); put(p.title, Synth::name(i)); p.defaultNormalizedValue = i == 0 ? 0.5 : 0; p.stepCount = i == 1 ? 2 : 0; }
        else if (i == Synth::kParams) { p.id = kProgram; put(p.title, "Program"); p.stepCount = 2; p.flags = ParameterInfo::kIsProgramChange | ParameterInfo::kIsList; }
        else if (i < kFixed) { p.id = i == Synth::kParams + 1 ? kMessages : kWrongThread; put(p.title, p.id == kMessages ? "Messages" : "Wrong thread"); p.flags = ParameterInfo::kIsReadOnly; }
        else { p.id = kBendBase + ParamID(i - kFixed); put(p.title, "MIDI CC " + std::to_string(i - kFixed) + "|129"); p.defaultNormalizedValue = 0.5; }
        return kResultOk;
    }
    tresult PLUGIN_API getParamStringByValue(ParamID id, ParamValue v, String128 o) override {
        char b[64];
        if (id == kProgram) snprintf(b, sizeof b, "%s", kPrograms[int(v * 2 + 0.5)]);
        else if (id >= kCcBase && id < kCcBase + 2048) { uint8_t m[] = {uint8_t(0xB0 | (id - kCcBase) >> 7), uint8_t((id - kCcBase) & 127), uint8_t(v * 127 + 0.5)}; s.midi(m); }
        else if (id < ParamID(Synth::kParams)) Synth::show(int(id), v, b, sizeof b);
        else snprintf(b, sizeof b, "%g", v);
        put(o, b);
        return kResultOk;
    }
    tresult PLUGIN_API getParamValueByString(ParamID, TChar*, ParamValue& v) override { v = 0; return kResultOk; }  // "understands" everything, as some do
    ParamValue PLUGIN_API normalizedParamToPlain(ParamID, ParamValue v) override { return v; }
    ParamValue PLUGIN_API plainParamToNormalized(ParamID, ParamValue v) override { return v; }
    ParamValue PLUGIN_API getParamNormalized(ParamID id) override {
        if (id == kProgram) return program;
        if (id == kMessages) return std::min(1.0, messages / 100);
        if (id == kWrongThread) return std::min(1.0, wrong / 100);
        return id < ParamID(Synth::kParams) ? s.param(int(id)) : 0;
    }
    tresult PLUGIN_API setParamNormalized(ParamID id, ParamValue v) override {
        if (id == kProgram) { program = v; s.program(int(v * 2 + 0.5)); if (handler) handler->restartComponent(kParamValuesChanged); }
        else if (id >= kCcBase && id < kCcBase + 2048) { uint8_t m[] = {uint8_t(0xB0 | (id - kCcBase) >> 7), uint8_t((id - kCcBase) & 127), uint8_t(v * 127 + 0.5)}; s.midi(m); }
        else if (id < ParamID(Synth::kParams)) { s.param(int(id)) = v; if (kLatency && id == 1 && handler) handler->restartComponent(kLatencyChanged); }
        return kResultOk;
    }
    tresult PLUGIN_API setComponentHandler(IComponentHandler* h) override { handler = IPtr<IComponentHandler>(h); return kResultOk; }
    IPlugView* PLUGIN_API createView(FIDString name) override;
    // IMidiMapping
    tresult PLUGIN_API getMidiControllerAssignment(int32 bus, int16 ch, CtrlNumber c, ParamID& id) override {
        if (bus || ch < 0 || ch > 15) return kResultFalse;
        if ((kFlags & kMpe) && (c == 6 || c == 100 || c == 101)) { id = kCcBase + ParamID(ch) * 128 + ParamID(c); return kResultTrue; }
        if (c != kPitchBend) return kResultFalse;
        id = kBendBase + ParamID(ch);
        return kResultTrue;
    }
    // INoteExpressionController
    int32 PLUGIN_API getNoteExpressionCount(int32, int16) override { return 1; }
    tresult PLUGIN_API getNoteExpressionInfo(int32, int16, int32 i, NoteExpressionTypeInfo& o) override { if (i) return kInvalidArgument; o = {}; o.typeId = kTuningTypeID; o.valueDesc.maximum = 1; o.valueDesc.defaultValue = 0.5; return kResultOk; }
    tresult PLUGIN_API getNoteExpressionStringByValue(int32, int16, NoteExpressionTypeID, NoteExpressionValue, String128) override { return kNotImplemented; }
    tresult PLUGIN_API getNoteExpressionValueByString(int32, int16, NoteExpressionTypeID, const TChar*, NoteExpressionValue&) override { return kNotImplemented; }
    // IUnitInfo
    int32 PLUGIN_API getUnitCount() override { return 1; }
    tresult PLUGIN_API getUnitInfo(int32, UnitInfo& u) override { u = {}; u.id = kRootUnitId; u.parentUnitId = kNoParentUnitId; u.programListId = 5; put(u.name, "Root"); return kResultOk; }
    int32 PLUGIN_API getProgramListCount() override { return 1; }
    tresult PLUGIN_API getProgramListInfo(int32, ProgramListInfo& p) override { p = {}; p.id = 5; p.programCount = 3; put(p.name, "Factory"); return kResultOk; }
    tresult PLUGIN_API getProgramName(ProgramListID, int32 i, String128 n) override { put(n, kPrograms[i]); return kResultOk; }
    tresult PLUGIN_API getProgramInfo(ProgramListID, int32, Steinberg::Vst::CString, String128) override { return kNotImplemented; }
    tresult PLUGIN_API hasProgramPitchNames(ProgramListID, int32) override { return kResultFalse; }
    tresult PLUGIN_API getProgramPitchName(ProgramListID, int32, int16, String128) override { return kNotImplemented; }
    UnitID PLUGIN_API getSelectedUnit() override { return kRootUnitId; }
    tresult PLUGIN_API selectUnit(UnitID) override { return kResultOk; }
    tresult PLUGIN_API getUnitByBus(MediaType, BusDirection, int32, int32, UnitID& u) override { u = kRootUnitId; return kResultOk; }
    tresult PLUGIN_API setUnitProgramData(int32, int32, IBStream*) override { return kNotImplemented; }
};

#ifdef _WIN32
class View final : public IPlugView {
    Gui g;
    IPlugFrame* frame = nullptr;
public:
    virtual ~View() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(IPlugView) MQ_QUERY_END(IPlugView)
    tresult PLUGIN_API isPlatformTypeSupported(FIDString t) override { return !strcmp(t, kPlatformTypeHWND) ? kResultTrue : kResultFalse; }
    tresult PLUGIN_API attached(void* p, FIDString) override {
        if (!g.open(p)) return kResultFalse;
        ViewRect r(0, 0, 400, 150);  // asks for more room, as many do
        if (frame) frame->resizeView(this, &r);
        return kResultOk;
    }
    tresult PLUGIN_API removed() override { g.close(); return kResultOk; }
    tresult PLUGIN_API onWheel(float) override { return kResultFalse; }
    tresult PLUGIN_API onKeyDown(char16, int16, int16) override { return kResultFalse; }
    tresult PLUGIN_API onKeyUp(char16, int16, int16) override { return kResultFalse; }
    tresult PLUGIN_API getSize(ViewRect* r) override { *r = ViewRect(0, 0, g.w, g.ht); return kResultOk; }
    tresult PLUGIN_API onSize(ViewRect* r) override { g.size(r->getWidth(), r->getHeight()); return kResultOk; }
    tresult PLUGIN_API onFocus(TBool) override { return kResultOk; }
    tresult PLUGIN_API setFrame(IPlugFrame* f) override { frame = f; return kResultOk; }
    tresult PLUGIN_API canResize() override { return kResultTrue; }
    tresult PLUGIN_API checkSizeConstraint(ViewRect*) override { return kResultTrue; }
};
IPlugView* PLUGIN_API Both::createView(FIDString) { return new View; }
#else
IPlugView* PLUGIN_API Both::createView(FIDString) { return nullptr; }
#endif

class Factory final : public IPluginFactory2 {
public:
    virtual ~Factory() = default;
    MQ_STATIC_REFS
    MQ_QUERY_BEGIN MQ_IFACE(IPluginFactory) MQ_IFACE(IPluginFactory2) MQ_QUERY_END(IPluginFactory2)
    tresult PLUGIN_API getFactoryInfo(PFactoryInfo* i) override { *i = PFactoryInfo("Maqamusic tests", "", "", 0); return kResultOk; }
    int32 PLUGIN_API countClasses() override { return kFlags & kSingle ? 1 : 2; }
    tresult PLUGIN_API getClassInfo(int32 i, PClassInfo* c) override { PClassInfo2 x; getClassInfo2(i, &x); *c = PClassInfo(x.cid, x.cardinality, x.category, x.name); return kResultOk; }
    tresult PLUGIN_API getClassInfo2(int32 i, PClassInfo2* c) override {
        TUID id;
        (i ? kCtrlId : kCompId).toTUID(id);
        *c = PClassInfo2(id, PClassInfo::kManyInstances, i ? kVstComponentControllerClass : kVstAudioEffectClass, MQT_NAME " VST3", kDistributable, i ? "" : kInstrument ? "Instrument|Synth" : "Fx", "", "1.0.0", "VST 3");
        return kResultOk;
    }
    tresult PLUGIN_API createInstance(FIDString cid, FIDString iid, void** obj) override {
        TUID a, b;
        kCompId.toTUID(a);
        kCtrlId.toTUID(b);
        *obj = nullptr;
        bool isComp = !memcmp(cid, a, 16);
        if (!isComp && memcmp(cid, b, 16)) return kNoInterface;
        if (isComp) onLoad();
        auto* x = new Both(isComp, !isComp || (kFlags & kSingle));
        tresult r = x->queryInterface(iid, obj);
        x->release();
        return r;
    }
};

extern "C" SMTG_EXPORT_SYMBOL IPluginFactory* PLUGIN_API GetPluginFactory() { static Factory f; return &f; }
