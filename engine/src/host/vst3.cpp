// VST3 host.
#include <cmath>
#include <memory>
#include <set>
#include "host/base.h"
#include "host/editor.h"
#include "host/paramtext.h"
#include "host/voices.h"
#include "host/vst3com.h"
#ifdef _WIN32
#include <windows.h>
#include <shlobj.h>
#endif

namespace mq::host {
using namespace v3;
using namespace Steinberg::Vst;
namespace {

std::string s128(const char16* s) { return trimmed(toUtf8(reinterpret_cast<const char16_t*>(s), 128)); }

std::string uidText(const TUID t) { char b[64] = {}; FUID::fromTUID(t).toString(b); return b; }
bool uidFrom(const std::string& s, TUID out) {
    FUID f;
    if (s.size() != 32 || !f.fromString(s.c_str())) return false;
    f.toTUID(out);
    return true;
}

IPluginFactory* openFactory(const std::string& path, std::string& err) {
    static std::map<std::string, IPluginFactory*> loaded;
    std::string bin = vst3Binary(path);
    if (bin.empty()) { err = "the bundle has no version for this computer"; return nullptr; }
    auto it = loaded.find(bin);
    if (it != loaded.end()) return it->second;
    void* lib = loadLibrary(bin, err);
    if (!lib) return nullptr;
#ifdef _WIN32
    using Init = bool(PLUGIN_API*)();
    for (const char* n : {"InitDll", "_InitDll@0"})
        if (auto f = reinterpret_cast<Init>(findSymbol(lib, n))) { if (!f()) { err = "the plug-in refused to start"; return nullptr; } break; }
#else
    if (auto f = reinterpret_cast<bool (*)(void*)>(findSymbol(lib, "ModuleEntry"))) if (!f(lib)) { err = "the plug-in refused to start"; return nullptr; }
#endif
    void* g = findSymbol(lib, "GetPluginFactory");
    if (!g) g = findSymbol(lib, "_GetPluginFactory@0");
    if (!g) { err = "this file is not a VST 3 plug-in"; return nullptr; }
    IPluginFactory* f = reinterpret_cast<GetFactoryProc>(g)();
    if (!f) { err = "the plug-in did not start"; return nullptr; }
    if (auto f3 = MQ_QUERY(IPluginFactory3, f)) f3->setHostContext(static_cast<IHostApplication*>(&HostApp::get()));
    loaded[bin] = f;
    return f;
}

void listClasses(IPluginFactory* f, const std::string& path, std::vector<PluginDesc>& out) {
    PFactoryInfo fi;
    f->getFactoryInfo(&fi);
    auto f2 = MQ_QUERY(IPluginFactory2, f);
    auto f3 = MQ_QUERY(IPluginFactory3, f);
    for (int32 i = 0; i < f->countClasses(); ++i) {
        PluginDesc d;
        std::string cat, sub;
        PClassInfoW w;
        PClassInfo2 c2;
        PClassInfo c;
        if (f3 && f3->getClassInfoUnicode(i, &w) == kResultOk) {
            cat = fromUnknown(w.category, sizeof w.category);
            d.uid = uidText(w.cid);
            d.name = toUtf8(reinterpret_cast<const char16_t*>(w.name), PClassInfo::kNameSize);
            d.vendor = toUtf8(reinterpret_cast<const char16_t*>(w.vendor), PClassInfoW::kVendorSize);
            d.version = toUtf8(reinterpret_cast<const char16_t*>(w.version), PClassInfoW::kVersionSize);
            sub = fromUnknown(w.subCategories, sizeof w.subCategories);
        } else if (f2 && f2->getClassInfo2(i, &c2) == kResultOk) {
            cat = fromUnknown(c2.category, sizeof c2.category);
            d.uid = uidText(c2.cid);
            d.name = fromUnknown(c2.name, sizeof c2.name);
            d.vendor = fromUnknown(c2.vendor, sizeof c2.vendor);
            d.version = fromUnknown(c2.version, sizeof c2.version);
            sub = fromUnknown(c2.subCategories, sizeof c2.subCategories);
        } else if (f->getClassInfo(i, &c) == kResultOk) {
            cat = fromUnknown(c.category, sizeof c.category);
            d.uid = uidText(c.cid);
            d.name = fromUnknown(c.name, sizeof c.name);
        }
        if (cat != kVstAudioEffectClass) continue;
        if (d.vendor.empty()) d.vendor = fromUnknown(fi.vendor, sizeof fi.vendor);
        d.name = trimmed(d.name);
        if (d.name.empty()) d.name = baseName(path);
        d.format = "vst3";
        d.path = path;
        d.instrument = sub.find("Instrument") != std::string::npos;
        d.effect = sub.find("Fx") != std::string::npos || !d.instrument;
        for (size_t k = 0; (k = sub.find('|', k)) != std::string::npos; k += 2) sub.replace(k, 1, ", ");
        d.category = sub;
        d.bits = int(sizeof(void*) * 8);
        out.push_back(d);
    }
}

constexpr int kCtrls = 131;
struct Change { ParamID id; double value; };

class Vst3;

class Handler final : public IComponentHandler, public IComponentHandler2, public IUnitHandler, public IPlugFrame {
public:
    Vst3* owner;  // cleared when the plug-in closes: late calls then do nothing
    explicit Handler(Vst3* o) : owner(o) {}
    virtual ~Handler() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(IComponentHandler) MQ_IFACE(IComponentHandler2) MQ_IFACE(IUnitHandler) MQ_IFACE(IPlugFrame) MQ_QUERY_END(IComponentHandler)
    tresult PLUGIN_API beginEdit(ParamID) override { return kResultOk; }
    tresult PLUGIN_API performEdit(ParamID id, ParamValue v) override;
    tresult PLUGIN_API endEdit(ParamID) override { return kResultOk; }
    tresult PLUGIN_API restartComponent(int32 flags) override;
    tresult PLUGIN_API setDirty(TBool state) override;
    tresult PLUGIN_API requestOpenEditor(FIDString) override { return kResultFalse; }
    tresult PLUGIN_API startGroupEdit() override { return kResultOk; }
    tresult PLUGIN_API finishGroupEdit() override { return kResultOk; }
    tresult PLUGIN_API notifyUnitSelection(UnitID) override { return kResultOk; }
    tresult PLUGIN_API notifyProgramListChange(ProgramListID, int32) override;
    tresult PLUGIN_API resizeView(IPlugView* view, ViewRect* r) override;
};

class Vst3 final : public HostedPlugin, VoiceSink {
    friend class Handler;
    IPtr<IComponent> comp;
    IPtr<IAudioProcessor> proc;
    IPtr<IEditController> ctrl;
    IPtr<Handler> handler;
    IPtr<Connection> toCtrl, toComp;
    bool separate = false;
    TUID cid{};

    std::vector<ParamID> ids;
    std::vector<ParamInfo> infos;
    std::vector<int32> steps;
    std::map<ParamID, uint32_t> byId;
    // Automation reaches the processor directly; the controller hears of it here.
    std::unique_ptr<std::atomic<double>[]> echo;
    std::unique_ptr<std::atomic<bool>[]> echoNew;
    std::atomic<bool> anyEcho{false};
    std::mutex producer;
    Spsc<Change, 8192> toAudio;
    Spsc<Change, 4096> toMain;

    ParamID midiMap[16][kCtrls];
    VoiceRouter router;
    std::string route = "none";
    bool hasExpression = false, routeChosen = false, needMpe = false, mpeOn = false, centre = false;
    uint32_t bendMask = 0;     // channels with a pitch bend parameter of their own
    double range = 2;
    int eventChannels = 0;

    BusBuffers ins, outs;
    std::vector<AudioBusBuffers> inBufs, outBufs;
    ParamChanges inChanges{1024}, outChanges{256};
    EventList inEvents{4096}, outEvents{256};
    ProcessContext ctx{};
    int64 steady = 0;
    bool active = false, sideActive = false;
    int processMode = kRealtime;
    std::atomic<bool> wantSide{false}, wantDirty{false}, wantPrograms{false};
    std::atomic<int32> wantRestart{0};
    std::atomic<int> latencySamples{0};

    IPtr<IPlugView> view;
    std::unique_ptr<EditorWindow> win;
    int editorKnown = -1;
    bool sizing = false;

    int programParam = -1;
    std::vector<std::string> programs;
    std::vector<std::string> presetFiles;
    bool filesRead = false;
    int preset = -1;

    void push(ParamID id, double v) {
        std::lock_guard<std::mutex> l(producer);
        toAudio.push({id, v});
    }

    // ---- setup ----
    void readParams() {
        ids.clear();
        infos.clear();
        steps.clear();
        byId.clear();
        programParam = -1;
        programs.clear();
        std::map<UnitID, std::string> units;
        std::map<UnitID, ProgramListID> unitLists;
        auto ui = MQ_QUERY(IUnitInfo, ctrl);
        if (ui) for (int32 i = 0; i < ui->getUnitCount(); ++i) {
            UnitInfo u{};
            if (ui->getUnitInfo(i, u) == kResultOk) { if (u.id != kRootUnitId) units[u.id] = s128(u.name); unitLists[u.id] = u.programListId; }
        }
        int32 n = ctrl ? ctrl->getParameterCount() : 0;
        for (int32 i = 0; i < n; ++i) {
            ParameterInfo p{};
            if (ctrl->getParameterInfo(i, p) != kResultOk) continue;
            ParamInfo o;
            o.name = s128(p.title);
            // Stand-ins that frameworks add only to receive MIDI: thousands of
            // them, meaningless to a person. midiMap still reaches them.
            if (o.name.compare(0, 8, "MIDI CC ") == 0 || (o.name.compare(0, 9, "MIDI Ch. ") == 0 && o.name.find(" CC ") != std::string::npos)) continue;
            o.index = uint32_t(ids.size());
            o.id = std::to_string(p.id);
            o.unit = s128(p.units);
            auto u = units.find(p.unitId);
            if (u != units.end()) o.group = u->second;
            o.def = p.defaultNormalizedValue;
            o.steps = p.stepCount;
            o.automatable = p.flags & ParameterInfo::kCanAutomate;
            o.readOnly = p.flags & ParameterInfo::kIsReadOnly;
            o.bypass = p.flags & ParameterInfo::kIsBypass;
            bool numbered = false;  // "#001", "P001": unused slots
            if (o.name.size() > 1 && (o.name[0] == '#' || o.name[0] == 'P')) numbered = o.name.find_first_not_of("0123456789", 1) == std::string::npos;
            o.hidden = (p.flags & ParameterInfo::kIsHidden) || o.name.empty() || o.name == "-" || numbered;
            if ((p.flags & ParameterInfo::kIsProgramChange) && programParam < 0) {
                programParam = int(o.index);
                auto l = unitLists.find(p.unitId);
                if (ui && l != unitLists.end() && l->second != kNoProgramListId)
                    for (int32 k = 0; k < ui->getProgramListCount(); ++k) {
                        ProgramListInfo pl{};
                        if (ui->getProgramListInfo(k, pl) != kResultOk || pl.id != l->second) continue;
                        for (int32 x = 0; x < pl.programCount && x < 20000; ++x) {
                            String128 nm{};
                            ui->getProgramName(pl.id, x, nm);
                            std::string s = s128(nm);
                            programs.push_back(s.empty() ? "Program " + std::to_string(x + 1) : s);
                        }
                    }
                if (programs.empty()) for (int32 x = 0; p.stepCount > 0 && x <= p.stepCount && x < 4096; ++x) {
                    String128 nm{};
                    ctrl->getParamStringByValue(p.id, double(x) / p.stepCount, nm);
                    std::string s = s128(nm);
                    programs.push_back(s.empty() ? "Program " + std::to_string(x + 1) : s);
                }
            }
            byId[p.id] = o.index;
            ids.push_back(p.id);
            steps.push_back(p.stepCount);
            infos.push_back(std::move(o));
        }
        echo.reset(new std::atomic<double>[ids.size() + 1]);
        echoNew.reset(new std::atomic<bool>[ids.size() + 1]);
        for (size_t i = 0; i <= ids.size(); ++i) { echo[i] = 0; echoNew[i] = false; }
    }

    void readMapping() {
        for (auto& c : midiMap) for (auto& x : c) x = kNoParamId;
        bendMask = 0;
        eventChannels = 0;
        if (comp->getBusCount(kEvent, kInput) > 0) {
            BusInfo b{};
            comp->getBusInfo(kEvent, kInput, 0, b);
            eventChannels = std::max(1, std::min(16, int(b.channelCount)));
        }
        hasExpression = false;
        if (!eventChannels) return;
        if (auto mm = MQ_QUERY(IMidiMapping, ctrl)) {
            std::set<ParamID> bends;
            for (int16 ch = 0; ch < eventChannels; ++ch)
                for (int16 cc = 0; cc < 130; ++cc) {
                    ParamID id = kNoParamId;
                    if (mm->getMidiControllerAssignment(0, ch, CtrlNumber(cc), id) == kResultTrue) midiMap[ch][cc] = id;
                }
            for (int ch = 0; ch < eventChannels; ++ch)
                if (midiMap[ch][kPitchBend] != kNoParamId && bends.insert(midiMap[ch][kPitchBend]).second) bendMask |= 1u << ch;
        }
        if (auto ne = MQ_QUERY(INoteExpressionController, ctrl))
            for (int32 i = 0; i < ne->getNoteExpressionCount(0, 0); ++i) {
                NoteExpressionTypeInfo info{};
                if (ne->getNoteExpressionInfo(0, 0, i, info) == kResultOk && info.typeId == kTuningTypeID) hasExpression = true;
            }
    }
    // Keeps a chosen route while the plug-in still offers it.
    void setupRouter() {
        auto r = tuningRoutes();
        if (r.empty()) route = "none";
        else if (!routeChosen || std::find(r.begin(), r.end(), route) == r.end()) route = r[0];
        auto m = modeOf(route);
        router.setup(m, route == "mpe" ? bendMask & 0xFFFEu : m == VoiceRouter::Channels ? bendMask : m == VoiceRouter::PerNote ? (1u << eventChannels) - 1 : 1u, range);
        needMpe = route == "mpe" || mpeOn;
    }

    void deactivate() {
        if (!active) return;
        proc->setProcessing(false);
        comp->setActive(false);
        active = false;
    }
    bool activate(std::string& err) {
        ProcessSetup setup{processMode, kSample32, maxFrames, rate};
        if (proc->setupProcessing(setup) == kInvalidArgument) { err = "the plug-in did not accept these audio settings"; return false; }
        int32 nIn = comp->getBusCount(kAudio, kInput), nOut = comp->getBusCount(kAudio, kOutput);
        // Never null, even for no buses: some plug-ins read the pointer first.
        std::vector<SpeakerArrangement> a(size_t(nIn) + 1), b(size_t(nOut) + 1);
        for (int32 i = 0; i < nIn; ++i) proc->getBusArrangement(kInput, i, a[size_t(i)]);
        for (int32 i = 0; i < nOut; ++i) proc->getBusArrangement(kOutput, i, b[size_t(i)]);
        auto a0 = a, b0 = b;
        if (nIn) a[0] = SpeakerArr::kStereo;
        if (nOut) b[0] = SpeakerArr::kStereo;
        if (proc->setBusArrangements(a.data(), nIn, b.data(), nOut) != kResultTrue) proc->setBusArrangements(a0.data(), nIn, b0.data(), nOut);
        auto layout = [&](BusDirection dir, int32 n) {
            std::vector<int> v;
            for (int32 i = 0; i < n; ++i) {
                BusInfo bi{};
                comp->getBusInfo(kAudio, dir, i, bi);
                SpeakerArrangement s = 0;
                int c = proc->getBusArrangement(dir, i, s) == kResultTrue ? SpeakerArr::getChannelCount(s) : bi.channelCount;
                v.push_back(std::max(0, std::min(64, c)));
                comp->activateBus(kAudio, dir, i, i == 0 || (dir == kInput && i == 1 && sideActive));
            }
            return v;
        };
        ins.setup(layout(kInput, nIn), maxFrames);
        outs.setup(layout(kOutput, nOut), maxFrames);
        auto wrap = [](BusBuffers& x) {
            std::vector<AudioBusBuffers> v(x.chans.size() + 1);
            for (size_t i = 0; i < x.chans.size(); ++i) { v[i].numChannels = x.chans[i]; v[i].channelBuffers32 = x.bus[i]; }
            return v;
        };
        inBufs = wrap(ins);
        outBufs = wrap(outs);
        for (int32 i = 0; i < comp->getBusCount(kEvent, kInput); ++i) comp->activateBus(kEvent, kInput, i, i == 0);
        tresult r = comp->setActive(true);
        if (r != kResultOk && r != kNotImplemented) { err = "the plug-in could not be switched on"; return false; }
        active = true;
        latencySamples = int(std::min<uint32>(proc->getLatencySamples(), 10000000));
        proc->setProcessing(true);
        return true;
    }

    // ---- events ----
    void on(int f, int ch, int key, float vel, int32_t id, double cents) override {
        if (auto* e = inEvents.add(f, Event::kNoteOnEvent)) { e->flags = Event::kIsLive; e->noteOn.channel = int16(ch); e->noteOn.pitch = int16(key); e->noteOn.velocity = vel; e->noteOn.noteId = id; e->noteOn.tuning = float(cents); }
    }
    void off(int f, int ch, int key, float vel, int32_t id) override {
        if (auto* e = inEvents.add(f, Event::kNoteOffEvent)) { e->flags = Event::kIsLive; e->noteOff.channel = int16(ch); e->noteOff.pitch = int16(key); e->noteOff.velocity = vel; e->noteOff.noteId = id; }
    }
    void tune(int f, int, int, int32_t id, double semis) override {
        if (auto* e = inEvents.add(f, Event::kNoteExpressionValueEvent)) { e->noteExpressionValue.typeId = kTuningTypeID; e->noteExpressionValue.noteId = id; e->noteExpressionValue.value = std::max(0.0, std::min(1.0, 0.5 + semis / 240.0)); }
    }
    void bend(int f, int ch, double b) override { if (midiMap[ch][kPitchBend] != kNoParamId) inChanges.add(midiMap[ch][kPitchBend], f, 0.5 + b / 2); }
    void cc(int f, int ch, int c, float v) override { if (c >= 0 && c < 129 && midiMap[ch][c] != kNoParamId) inChanges.add(midiMap[ch][c], f, v); }

    void drainOut() {
        for (int32 i = 0; i < outChanges.getParameterCount(); ++i) {
            auto* q = outChanges.getParameterData(i);
            int32 at;
            ParamValue v;
            if (q->getPointCount() > 0 && q->getPoint(q->getPointCount() - 1, at, v) == kResultOk) toMain.push({q->getParameterId(), v});
        }
    }
    // Hands waiting values to a plug-in that is not being played. Gate held.
    void flushNow() {
        while (active && !toAudio.empty()) {
            inChanges.clear();
            outChanges.clear();
            inEvents.clear();
            outEvents.clear();
            Change c;
            while (!inChanges.full() && toAudio.pop(c)) inChanges.add(c.id, 0, c.value);
            Steinberg::Vst::ProcessData pd;
            pd.processMode = processMode;
            pd.inputParameterChanges = &inChanges;
            pd.outputParameterChanges = &outChanges;
            pd.inputEvents = &inEvents;
            pd.outputEvents = &outEvents;
            pd.processContext = &ctx;
            AudioScope as;
            FpGuard g;
            proc->process(pd);
            drainOut();
        }
    }

public:
    bool open(const PluginDesc& want, std::string& err) {
        auto* f = openFactory(want.path, err);
        if (!f) return false;
        std::vector<PluginDesc> all;
        listClasses(f, want.path, all);
        for (auto& x : all) if (want.uid.empty() || lower(x.uid) == lower(want.uid)) { d = x; break; }
        if (d.uid.empty() || !uidFrom(d.uid, cid)) { err = "the plug-in is not in this file"; return false; }
        IComponent* c = nullptr;
        if (f->createInstance(cid, INLINE_UID_OF(IComponent), reinterpret_cast<void**>(&c)) != kResultOk || !c) { err = "the plug-in did not start"; return false; }
        comp = owned(c);
        FUnknown* host = static_cast<IHostApplication*>(&HostApp::get());
        if (comp->initialize(host) != kResultOk) { comp.reset(); err = "the plug-in did not start"; return false; }
        proc = MQ_QUERY(IAudioProcessor, comp);
        if (!proc) { err = "the plug-in has no audio part"; return false; }
        ctrl = MQ_QUERY(IEditController, comp);
        if (!ctrl) {
            TUID k{};
            IEditController* e = nullptr;
            if (comp->getControllerClassId(k) == kResultOk && f->createInstance(k, INLINE_UID_OF(IEditController), reinterpret_cast<void**>(&e)) == kResultOk && e) {
                ctrl = owned(e);
                separate = true;
                ctrl->initialize(host);
            }
        }
        if (ctrl) {
            handler = owned(new Handler(this));
            ctrl->setComponentHandler(handler);
            if (separate) {
                auto a = MQ_QUERY(Steinberg::Vst::IConnectionPoint, comp);
                auto b = MQ_QUERY(Steinberg::Vst::IConnectionPoint, ctrl);
                if (a && b) {
                    toCtrl = owned(new Connection(a, b, isMainThread));
                    toComp = owned(new Connection(b, a, isMainThread));
                    toCtrl->open();
                    toComp->open();
                }
            }
            auto s = owned(new Stream);
            if (comp->getState(s) == kResultOk) { s->seek(0, IBStream::kIBSeekSet, nullptr); ctrl->setComponentState(s); }
        }
        ctx.tempo = 120;
        ctx.timeSigNumerator = ctx.timeSigDenominator = 4;
        ctx.sampleRate = rate;
        ctx.state = ProcessContext::kTempoValid | ProcessContext::kTimeSigValid;
        readParams();
        readMapping();
        setupRouter();
        return true;
    }
    ~Vst3() override {
        closeEditor();
        GateLock l(gate);
        if (proc && comp) deactivate();
        if (handler) handler->owner = nullptr;
        if (toCtrl) toCtrl->close();
        if (toComp) toComp->close();
        if (ctrl) { ctrl->setComponentHandler(nullptr); if (separate) ctrl->terminate(); }
        ctrl.reset();
        proc.reset();
        if (comp) comp->terminate();
        comp.reset();
    }

    bool prepare(double sr, int frames, std::string& err) override {
        GateLock l(gate);
        deactivate();
        rate = sr;
        maxFrames = frames;
        if (!activate(err)) return false;
        // Some only publish parameters and MIDI mapping once the buses are set.
        if (ctrl && ids.empty()) readParams();
        readMapping();
        setupRouter();
        prepared = true;
        flushNow();
        return true;
    }
    void release() override { GateLock l(gate); prepared = false; deactivate(); }

    void run(const mq::ProcessData& p) noexcept override {
        AudioScope as;
        FpGuard fp;
        if (p.inCh > 2 && !sideActive && ins.chans.size() > 1) wantSide = true;
        inChanges.clear();
        outChanges.clear();
        inEvents.clear();
        outEvents.clear();
        if (resetWanted.exchange(false) && played.exchange(false)) {
            router.allOff(*this);
            proc->setProcessing(false);
            proc->setProcessing(true);
        }
        if (centre) {  // a bend left over from another route would stay in force
            centre = false;
            for (int ch = 0; ch < 16; ++ch) bend(0, ch, 0);
        }
        if (needMpe) { needMpe = false; sendMpe(*this, mpeOn = route == "mpe"); }
        Change c;
        while (!inChanges.full() && toAudio.pop(c)) inChanges.add(c.id, 0, c.value);
        for (int i = 0; i < p.paramCount; ++i) {
            uint32_t k = p.params[i].index;
            if (k >= ids.size()) continue;
            inChanges.add(ids[k], p.params[i].frame, p.params[i].value);
            echo[k].store(p.params[i].value, std::memory_order_relaxed);
            echoNew[k].store(true, std::memory_order_release);
            anyEcho.store(true, std::memory_order_release);
        }
        inOrder(p, [&](const NoteEvent* n, const CcEvent* e) { if (n) router.note(*n, *this); else router.controller(*e, *this); });

        if (p.transport) {
            auto& t = *p.transport;
            ctx.state = ProcessContext::kTempoValid | ProcessContext::kTimeSigValid | ProcessContext::kProjectTimeMusicValid | ProcessContext::kBarPositionValid | ProcessContext::kContTimeValid;
            if (t.playing) ctx.state |= ProcessContext::kPlaying;
            if (t.recording) ctx.state |= ProcessContext::kRecording;
            if (t.looping) ctx.state |= ProcessContext::kCycleActive | ProcessContext::kCycleValid;
            ctx.projectTimeSamples = t.samplePos;
            ctx.projectTimeMusic = t.ppqPos;
            ctx.barPositionMusic = t.barStartPpq;
            ctx.cycleStartMusic = t.loopStartPpq;
            ctx.cycleEndMusic = t.loopEndPpq;
            ctx.tempo = t.bpm;
            ctx.timeSigNumerator = t.numerator;
            ctx.timeSigDenominator = t.denominator;
        }
        ctx.sampleRate = rate;
        ctx.continousTimeSamples = steady;
        ins.load(p);
        outs.clear(p.frames);
        for (auto& b : inBufs) b.silenceFlags = 0;
        for (auto& b : outBufs) b.silenceFlags = 0;
        Steinberg::Vst::ProcessData pd;
        pd.processMode = processMode;
        pd.symbolicSampleSize = kSample32;
        pd.numSamples = p.frames;
        pd.numInputs = int32(ins.chans.size());
        pd.numOutputs = int32(outs.chans.size());
        pd.inputs = pd.numInputs ? inBufs.data() : nullptr;
        pd.outputs = pd.numOutputs ? outBufs.data() : nullptr;
        pd.inputParameterChanges = &inChanges;
        pd.outputParameterChanges = &outChanges;
        pd.inputEvents = &inEvents;
        pd.outputEvents = &outEvents;
        pd.processContext = &ctx;
        proc->process(pd);
        steady += p.frames;
        outs.store(p);
        drainOut();
    }

    int latency() const override { return latencySamples; }
    double tailSeconds() const override {
        uint32 t = proc->getTailSamples();
        return t == kInfiniteTail ? 60 : std::max(d.instrument ? 2.0 : 0.0, std::min(60.0, double(t) / rate));
    }

    // ---- parameters ----
    std::vector<ParamInfo> params() override { return infos; }
    double getParam(uint32_t i) override {
        if (i >= ids.size()) return 0;
        return echoNew[i].load() ? echo[i].load() : ctrl->getParamNormalized(ids[i]);
    }
    void setParam(uint32_t i, double v) override {
        if (i >= ids.size()) return;
        v = std::max(0.0, std::min(1.0, v));
        echoNew[i] = false;
        ctrl->setParamNormalized(ids[i], v);
        push(ids[i], v);
        if (!audioRunning()) { GateLock l(gate); flushNow(); }
    }
    std::string paramText(uint32_t i, double v) override {
        if (i >= ids.size()) return {};
        String128 s{};
        if (ctrl->getParamStringByValue(ids[i], v, s) != kResultOk) return std::to_string(v);
        std::string t = s128(s);
        auto& unit = infos[i].unit;
        if (!unit.empty() && !endsWithNoCase(t, unit.c_str())) t += " " + unit;
        return t;
    }
    bool textToParam(uint32_t i, const std::string& s, double& v) override {
        if (i >= ids.size()) return false;
        auto w = toUtf16(trimmed(s));
        w.resize(128);
        double x = 0;
        // Many answer "ok" without understanding: believe only what reads back.
        if (ctrl->getParamValueByString(ids[i], reinterpret_cast<TChar*>(&w[0]), x) == kResultOk && x >= 0 && x <= 1) {
            double a, b;
            std::string back = paramText(i, x);
            bool na = numberIn(s, a), nb = numberIn(back, b);
            if (na && nb ? std::fabs(a - b) <= std::max(0.05, std::fabs(a) * 0.02) : lower(back).find(lower(trimmed(s))) != std::string::npos) { v = x; return true; }
        }
        return searchText(s, steps[i], [&](double y) { return paramText(i, y); }, v);
    }

    // ---- presets and state ----
    void findFiles() {
        if (filesRead) return;
        filesRead = true;
        auto clean = [](std::string s) { for (auto& c : s) if (strchr("\\/:*?\"<>|", c)) c = '_'; return s; };
        std::vector<std::string> roots;
#ifdef _WIN32
        for (int id : {CSIDL_PERSONAL, CSIDL_COMMON_APPDATA}) {
            wchar_t b[MAX_PATH] = {};
            if (SHGetFolderPathW(nullptr, id, nullptr, 0, b) == S_OK) roots.push_back(toUtf8(reinterpret_cast<char16_t*>(b), MAX_PATH));
        }
#endif
        for (auto& r : roots) {
            std::vector<std::pair<std::string, int>> todo{{joinPath(joinPath(joinPath(r, "VST3 Presets"), clean(d.vendor)), clean(d.name)), 0}};
            while (!todo.empty()) {
                auto x = todo.back();
                todo.pop_back();
                for (auto& f : listDir(x.first)) {
                    if (endsWithNoCase(f, ".vstpreset")) presetFiles.push_back(f);
                    else if (x.second < 6 && statPath(f).dir) todo.push_back({f, x.second + 1});
                }
            }
        }
    }
    std::vector<std::string> presets() override {
        findFiles();
        auto v = programs;
        for (auto& f : presetFiles) v.push_back(baseName(f));
        return v;
    }
    int currentPreset() override {
        if (preset >= int(programs.size())) return preset;
        if (programParam < 0 || programs.empty()) return preset;
        return int(std::lround(getParam(uint32_t(programParam)) * std::max(1, int(steps[size_t(programParam)]))));
    }
    bool loadPreset(int i) override {
        findFiles();
        int n = int(programs.size());
        if (i < 0 || i >= n + int(presetFiles.size())) return false;
        if (i < n) {
            setParam(uint32_t(programParam), double(i) / std::max(1, int(steps[size_t(programParam)])));
            preset = i;
            emit(PluginEvent::ParamsChanged);
            return true;
        }
        std::vector<uint8_t> b;
        if (!readFile(presetFiles[size_t(i - n)], b) || !loadState(b.data(), b.size())) return false;
        preset = i;
        return true;
    }

    // The state is an ordinary .vstpreset file.
    bool saveState(std::vector<uint8_t>& out) override {
        out.clear();
        if (!toAudio.empty()) { GateLock l(gate); flushNow(); }
        auto a = owned(new Stream), b = owned(new Stream);
        if (comp->getState(a) != kResultOk) a->data.clear();
        if (!ctrl || ctrl->getState(b) != kResultOk) b->data.clear();
        auto le = [&](uint64_t v, int n) { for (int i = 0; i < n; ++i) out.push_back(uint8_t(v >> (8 * i))); };
        auto tag = [&](const char* s) { out.insert(out.end(), s, s + 4); };
        tag("VST3");
        le(1, 4);
        out.insert(out.end(), d.uid.begin(), d.uid.end());
        uint64_t at = 48, na = a->data.size(), nb = b->data.size();
        le(at + na + nb, 8);
        out.insert(out.end(), a->data.begin(), a->data.end());
        out.insert(out.end(), b->data.begin(), b->data.end());
        tag("List");
        le(nb ? 2 : 1, 4);
        tag("Comp");
        le(at, 8);
        le(na, 8);
        if (nb) { tag("Cont"); le(at + na, 8); le(nb, 8); }
        return na || nb;
    }
    bool loadState(const uint8_t* p, size_t n) override {
        auto le = [&](size_t at, int k) { uint64_t v = 0; for (int i = k - 1; i >= 0; --i) v = v << 8 | p[at + size_t(i)]; return v; };
        if (n < 56 || memcmp(p, "VST3", 4)) return false;
        std::string id(reinterpret_cast<const char*>(p) + 8, 32);
        if (lower(id) != lower(d.uid)) return false;
        uint64_t list = le(40, 8);
        if (list > n - 8 || memcmp(p + list, "List", 4)) return false;
        uint64_t count = le(size_t(list) + 4, 4);
        IPtr<Stream> compState, ctrlState;
        for (uint64_t i = 0; i < count && list + 8 + (i + 1) * 20 <= n; ++i) {
            size_t e = size_t(list + 8 + i * 20);
            uint64_t off = le(e + 4, 8), size = le(e + 12, 8);
            if (off > n || size > n - off) return false;
            if (!memcmp(p + e, "Comp", 4)) compState = owned(new Stream(p + off, size_t(size)));
            if (!memcmp(p + e, "Cont", 4)) ctrlState = owned(new Stream(p + off, size_t(size)));
        }
        if (!compState) return false;
        GateLock l(gate);
        needMpe = route == "mpe";
        Change c;
        while (toAudio.pop(c)) {}  // older edits must not land on top
        for (size_t i = 0; i < ids.size(); ++i) echoNew[i] = false;
        bool ok = comp->setState(compState) == kResultOk;
        if (ctrl) {
            compState->seek(0, IBStream::kIBSeekSet, nullptr);
            ctrl->setComponentState(compState);
            if (ctrlState) ctrl->setState(ctrlState);
        }
        emit(PluginEvent::ParamsChanged);
        return ok;
    }

    // ---- window ----
    bool hasEditor() override {
#ifdef _WIN32
        if (view) return true;
        if (editorKnown < 0) {
            IPtr<IPlugView> v = ctrl ? owned(ctrl->createView(ViewType::kEditor)) : IPtr<IPlugView>();
            editorKnown = v && v->isPlatformTypeSupported(kPlatformTypeHWND) == kResultTrue;
        }
        return editorKnown == 1;
#else
        return false;
#endif
    }
    bool openEditor(const std::string& title) override {
        if (win) { win->show(); return true; }
        if (!hasEditor()) return false;
        view = owned(ctrl->createView(ViewType::kEditor));
        if (!view) return false;
        bool resize = view->canResize() == kResultTrue;
        win = EditorWindow::create(title, 600, 400, resize);
        if (!win) { view.reset(); return false; }
        view->setFrame(handler);
        auto scale = MQ_QUERY(IPlugViewContentScaleSupport, view);
        if (scale) scale->setContentScaleFactor(float(win->scale()));
        ViewRect r;
        if (view->getSize(&r) == kResultOk && r.getWidth() > 0) win->setClientSize(r.getWidth(), r.getHeight());
        win->onClose = [this] { closeEditor(); emit(PluginEvent::EditorClosed); };
        if (view->attached(win->handle(), kPlatformTypeHWND) != kResultOk) { closeEditor(); return false; }
        if (scale) scale->setContentScaleFactor(float(win->scale()));
        if (view->getSize(&r) == kResultOk && r.getWidth() > 0) win->setClientSize(r.getWidth(), r.getHeight());
        if (resize) {
            win->onSizing = [this](int& w, int& h) { ViewRect x(0, 0, w, h); if (view->checkSizeConstraint(&x) == kResultTrue) { w = x.getWidth(); h = x.getHeight(); } };
            win->onSized = [this](int w, int h) { if (!sizing) { ViewRect x(0, 0, w, h); view->onSize(&x); } };
        }
        win->show();
        return true;
    }
    void closeEditor() override {
        if (view) {
            view->setFrame(nullptr);
            view->removed();
            view.reset();
        }
        win.reset();
    }

    // ---- tuning ----
    std::string microtuning() const override { return microtuningOf(route); }
    std::vector<std::string> tuningRoutes() override {
        std::vector<std::string> v;
        if (!eventChannels) return v;
        bool several = bendMask & (bendMask - 1);
        if (hasExpression) v.push_back("expression");
        if (several) v.push_back("bend");
        if (several && midiMap[0][6] != kNoParamId && midiMap[0][100] != kNoParamId && midiMap[0][101] != kNoParamId) v.push_back("mpe");
        else if (bendMask) v.push_back("mono");
        v.push_back("noteon");
        if (several) v.push_back("mono");
        v.push_back("none");
        return v;
    }
    std::string tuning() const override { return route; }
    bool setTuning(const std::string& r) override {
        auto ok = tuningRoutes();
        if (std::find(ok.begin(), ok.end(), r) == ok.end()) return false;
        GateLock l(gate);
        if (r == "mpe") range = kMpeRange; else if (route == "mpe") range = 2;
        centre = true;
        route = r;
        routeChosen = true;
        d.tuningVerified = false;
        setupRouter();
        return true;
    }
    double bendRange() const override { return range; }
    void setBendRange(double r) override { GateLock l(gate); range = std::max(1.0, std::min(96.0, r)); setupRouter(); }

    void setOffline(bool on) override {
        rendering = on;
        int m = on ? kOffline : kRealtime;
        if (m == processMode) return;
        GateLock l(gate);
        processMode = m;
        if (active) restart();
    }
    void restart() {
        std::string err;
        flushNow();  // the change that caused the restart may still be on its way
        deactivate();
        if (!activate(err)) logLine("%s: %s", d.name.c_str(), err.c_str());
    }

    void onIdle() override {
        if (toCtrl) toCtrl->deliver();
        if (toComp) toComp->deliver();
        if (int32 f = wantRestart.exchange(0)) {
            if ((f & (kReloadComponent | kIoChanged | kLatencyChanged)) && active) {
                GateLock l(gate);
                restart();
                emit(PluginEvent::LatencyChanged);
            }
            if (f & (kReloadComponent | kParamTitlesChanged | kParamIDMappingChanged)) { GateLock l(gate); readParams(); }
            if (f & (kReloadComponent | kMidiCCAssignmentChanged | kNoteExpressionChanged | kIoChanged)) { GateLock l(gate); readMapping(); setupRouter(); }
            if (f & (kReloadComponent | kParamTitlesChanged | kParamValuesChanged | kParamIDMappingChanged)) emit(PluginEvent::ParamsChanged);
        }
        if (wantPrograms.exchange(false)) { GateLock l(gate); readParams(); emit(PluginEvent::ParamsChanged); }
        if (wantSide.exchange(false) && !sideActive) { GateLock l(gate); sideActive = true; if (active) restart(); }
        if (wantDirty.exchange(false)) emit(PluginEvent::StateDirty);
        if (anyEcho.exchange(false))
            for (size_t i = 0; i < ids.size(); ++i) if (echoNew[i].exchange(false)) ctrl->setParamNormalized(ids[i], echo[i]);
        Change c;
        while (toMain.pop(c)) if (ctrl) ctrl->setParamNormalized(c.id, c.value);
        if (!toAudio.empty() && !audioRunning()) { GateLock l(gate); flushNow(); }
    }

    void edited(ParamID id, double v) {
        push(id, v);
        auto it = byId.find(id);
        if (it == byId.end()) return;
        PluginEvent e;
        e.type = PluginEvent::ParamEdited;
        e.index = it->second;
        e.value = v;
        emit(std::move(e));
    }
    void resize(ViewRect r) {
        if (!win || !view) return;
        sizing = true;
        win->setClientSize(r.getWidth(), r.getHeight());
        sizing = false;
        view->onSize(&r);
    }
};

tresult PLUGIN_API Handler::performEdit(ParamID id, ParamValue v) { if (owner) owner->edited(id, v); return kResultOk; }
tresult PLUGIN_API Handler::restartComponent(int32 f) { if (owner) owner->wantRestart.fetch_or(f); return kResultOk; }
tresult PLUGIN_API Handler::setDirty(TBool s) { if (owner && s) owner->wantDirty = true; return kResultOk; }
tresult PLUGIN_API Handler::notifyProgramListChange(ProgramListID, int32) { if (owner) owner->wantPrograms = true; return kResultOk; }
tresult PLUGIN_API Handler::resizeView(IPlugView*, ViewRect* r) { if (!owner || !r) return kInvalidArgument; owner->resize(*r); return kResultOk; }

}  // namespace

std::unique_ptr<IPlugin> createVst3(const PluginDesc& d, std::string& err) {
    auto p = std::make_unique<Vst3>();
    if (!p->open(d, err)) return nullptr;
    p->applyTuning(d);
    return p;
}

bool probeVst3(const std::string& path, std::vector<PluginDesc>& out, std::string& err) {
    auto* f = openFactory(path, err);
    if (!f) return false;
    listClasses(f, path, out);
    if (out.empty()) err = "the file contains no audio plug-in";
    return !out.empty();
}

}  // namespace mq::host
