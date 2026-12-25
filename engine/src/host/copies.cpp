// Exact chords from plug-ins that cannot tune notes separately: one copy of the
// plug-in for each pitch offset in use. Maqam music needs few offsets at once,
// so two copies are usually enough; more are made when the playing asks for them.
#include <cmath>
#include "host/base.h"
#include "host/host.h"
#include "host/voices.h"

namespace mq::host {
std::atomic<uint64_t> gReserve{uint64_t(1) << 30};
namespace {

constexpr double kCpuShare = 0.5;  // of a block, for all copies of one plug-in

class Copies final : public IPlugin {
    static constexpr int kMax = 6, kEvents = 1024, kVoices = 256;
    struct Copy {
        std::unique_ptr<IPlugin> p;
        // Audio thread:
        double cents = 0;
        int held = 0;
        uint64_t released = 0;
        std::atomic<float> cost{0};  // share of a block, smoothed
        double quiet = 0;  // seconds without a sound or a note
        std::vector<NoteEvent> ev;
        int n = 0;
    };
    struct Voice { bool used = false, held = false; int32_t id = 0; int copy = 0; uint64_t seq = 0; };
    PluginDesc d;
    Creator create;
    Copy c[kMax];
    std::atomic<int> count{1};
    std::atomic<bool> on{false}, more{false}, resetWanted{false};
    Voice voices[kVoices];
    uint64_t seq = 0;
    std::vector<float> l, r;
    double rate = 48000;
    int maxFrames = 0;  // 0: not prepared
    bool offline = false, failed = false;
    int64_t mirrorAt = 0;
    std::string route, notice;
    uint64_t perCopy = 0;  // memory the last copy took

    bool add() {
        int n = count;
        if (n >= kMax || failed) return false;
        double cpu = 0;
        for (int i = 0; i < n; ++i) cpu = std::max(cpu, double(c[i].cost.load()));
        uint64_t have = freeMemory();
        if (have < gReserve + perCopy) { failed = true; notice = "copies_memory"; return false; }
        if (!offline && cpu * (n + 1) > kCpuShare) { failed = true; notice = "copies_cpu"; return false; }
        std::string err;
        PluginDesc x = d;
        x.tuning = "mono";
        x.bendRange = c[0].p->bendRange();
        auto p = create(x, err);
        std::vector<uint8_t> st;
        if (p && c[0].p->saveState(st)) p->loadState(st.data(), st.size());
        if (p) p->setOffline(offline);
        if (!p || (maxFrames && !p->prepare(rate, maxFrames, err))) { failed = true; logLine("%s: no further copy: %s", d.name.c_str(), err.c_str()); return false; }
        p->setTuning("mono");
        p->setBendRange(x.bendRange);
        uint64_t now = freeMemory();
        perCopy = now < have ? have - now : 0;
        c[n].p = std::move(p);
        count.store(n + 1, std::memory_order_release);
        return true;
    }
    void ensure(int n) { while (on && count < n && add()) {} }
    void mirror() {
        std::vector<uint8_t> st;
        if (!c[0].p->saveState(st)) return;
        for (int i = 1; i < count; ++i) c[i].p->loadState(st.data(), st.size());
    }

    // Audio thread.
    Voice* find(int32_t id) {
        Voice* best = nullptr;
        for (auto& v : voices) if (v.used && v.id == id && (!best || (v.held != best->held ? v.held : v.seq > best->seq))) best = &v;
        return best;
    }
    int pick(double cents, int n) {
        int oldest = -1, near = 0;
        for (int i = 0; i < n; ++i) {
            if (c[i].cents == cents) return i;
            if (!c[i].held && (oldest < 0 || c[i].released < c[oldest].released)) oldest = i;
            if (std::fabs(c[i].cents - cents) < std::fabs(c[near].cents - cents)) near = i;
        }
        if (oldest >= 0) return oldest;
        // All busy with other offsets: this note is off until a further copy is there.
        more.store(true, std::memory_order_relaxed);
        return near;
    }
    void send(int i, const NoteEvent& e) { auto& x = c[i]; if (x.n < kEvents) x.ev[size_t(x.n++)] = e; }
    void release(Voice& v) { v.held = false; v.seq = ++seq; auto& x = c[v.copy]; if (x.held > 0) --x.held; x.released = seq; }
    void sort(const NoteEvent& e, int n) {
        if (e.type == NoteEvent::On) {
            if (Voice* v = find(e.voiceId)) if (v->held) { NoteEvent o = e; o.type = NoteEvent::Off; send(v->copy, o); release(*v); }
            Voice* v = &voices[0];
            for (auto& x : voices) { if (!x.used) { v = &x; break; } if (v->held != x.held ? v->held : x.seq < v->seq) v = &x; }
            if (v->used && v->held) release(*v);
            double cents = e.cents;
            int i = pick(cents, n);
            if (!c[i].held) c[i].cents = cents;
            NoteEvent x = e;
            x.cents = float(c[i].cents);  // never bend what is already sounding there
            *v = {true, true, e.voiceId, i, ++seq};
            ++c[i].held;
            send(i, x);
            return;
        }
        Voice* v = find(e.voiceId);
        if (!v) return;
        send(v->copy, e);
        if (e.type == NoteEvent::Tune) { if (v->held) c[v->copy].cents = e.cents; }
        else if (v->held) release(*v);
    }

public:
    Copies(const PluginDesc& want, Creator f) : d(want), create(std::move(f)) { for (auto& x : c) x.ev.resize(kEvents); }
    bool open(std::string& err) {
        PluginDesc x = d;
        if (d.tuning == "copies") x.tuning = "mono";
        c[0].p = create(x, err);
        if (!c[0].p) return false;
        std::string asked = d.tuning;
        bool verified = d.tuningVerified;
        d = c[0].p->desc();
        if (asked == "copies") { setTuning(asked); d.tuningVerified = verified; }
        else { route = c[0].p->tuning(); d.tuningVerified = c[0].p->tuningVerified(); }
        d.tuning = route;
        return true;
    }

    std::unique_ptr<IPlugin> takeFirst() { return std::move(c[0].p); }

    const PluginDesc& desc() const override { return d; }
    bool prepare(double sr, int frames, std::string& err) override {
        rate = sr;
        maxFrames = frames;
        l.assign(size_t(frames), 0.f);
        r.assign(size_t(frames), 0.f);
        for (int i = 0; i < count; ++i) if (!c[i].p->prepare(sr, frames, err)) return false;
        return true;
    }
    void release() override { maxFrames = 0; for (int i = 0; i < count; ++i) c[i].p->release(); }
    void process(const ProcessData& p) noexcept override {
        int n = on.load(std::memory_order_acquire) ? count.load(std::memory_order_acquire) : 1;
        if (n == 1 || p.frames > int(l.size())) { c[0].p->process(p); return; }
        if (resetWanted.exchange(false)) { for (auto& v : voices) v = Voice(); for (auto& x : c) { x.held = 0; x.cents = 0; } }
        for (int i = 0; i < n; ++i) c[i].n = 0;
        for (int i = 0; i < p.noteCount; ++i) sort(p.notes[i], n);
        for (int ch = 0; ch < p.outCh; ++ch) memset(p.out[ch], 0, size_t(p.frames) * sizeof(float));
        for (int i = 0; i < n; ++i) {
            auto& x = c[i];
            if (x.n || x.held || p.paramCount || p.ccCount) x.quiet = 0;
            // A copy that has been silent for a while need not cost anything.
            if (i && x.quiet > 2) continue;
            float* out[] = {l.data(), r.data()};
            ProcessData q = p;
            q.out = out;
            q.outCh = 2;
            q.notes = x.ev.data();
            q.noteCount = x.n;
            auto t0 = std::chrono::steady_clock::now();
            x.p->process(q);
            float took = float(std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count() * rate / p.frames);
            x.cost.store(x.cost.load(std::memory_order_relaxed) * 0.99f + took * 0.01f, std::memory_order_relaxed);
            float top = 0;
            for (int ch = 0; ch < std::min(2, p.outCh); ++ch) for (int k = 0; k < p.frames; ++k) { p.out[ch][k] += out[ch][k]; top = std::max(top, std::fabs(out[ch][k])); }
            x.quiet = top > 1e-5f || x.held ? 0 : x.quiet + p.frames / rate;
        }
    }
    void reset() override { resetWanted = true; for (int i = 0; i < count; ++i) { c[i].p->reset(); } }
    int latency() const override { return c[0].p->latency(); }
    double tailSeconds() const override { return c[0].p->tailSeconds(); }

    std::vector<ParamInfo> params() override { return c[0].p->params(); }
    double getParam(uint32_t i) override { return c[0].p->getParam(i); }
    void setParam(uint32_t i, double v) override { for (int k = 0; k < count; ++k) c[k].p->setParam(i, v); }
    std::string paramText(uint32_t i, double v) override { return c[0].p->paramText(i, v); }
    bool textToParam(uint32_t i, const std::string& s, double& v) override { return c[0].p->textToParam(i, s, v); }
    std::vector<std::string> presets() override { return c[0].p->presets(); }
    int currentPreset() override { return c[0].p->currentPreset(); }
    bool loadPreset(int i) override {
        if (!c[0].p->loadPreset(i)) return false;
        for (int k = 1; k < count; ++k) c[k].p->loadPreset(i);
        return true;
    }
    bool saveState(std::vector<uint8_t>& o) override { return c[0].p->saveState(o); }
    bool loadState(const uint8_t* p, size_t n) override {
        bool ok = c[0].p->loadState(p, n);
        if (ok) for (int k = 1; k < count; ++k) c[k].p->loadState(p, n);
        return ok;
    }
    bool hasEditor() override { return c[0].p->hasEditor(); }
    bool openEditor(const std::string& t) override { return c[0].p->openEditor(t); }
    void closeEditor() override { c[0].p->closeEditor(); }
    bool alive() const override { for (int i = 0; i < count; ++i) if (!c[i].p->alive()) return false; return true; }
    void setOffline(bool x) override {
        offline = x;
        // Nobody can make a copy in the middle of a render that runs faster than
        // the main thread notices.
        if (x) ensure(4);
        for (int i = 0; i < count; ++i) c[i].p->setOffline(x);
    }

    bool pollEvent(PluginEvent& e) override {
        if (more.exchange(false)) ensure(count + 1);
        if (!notice.empty()) { e = PluginEvent(); e.type = PluginEvent::Notice; e.text = notice; notice.clear(); return true; }
        PluginEvent x;
        for (int i = 1; i < count; ++i) while (c[i].p->pollEvent(x)) {}  // echoes of the first one
        if (mirrorAt && nowMs() >= mirrorAt) { mirrorAt = 0; if (on && count > 1) mirror(); }
        if (!c[0].p->pollEvent(e)) return false;
        // What is changed in the plug-in's own window has to reach the others: a
        // knob at once, a new sound when it has settled.
        if (count > 1) {
            if (e.type == PluginEvent::ParamEdited) for (int i = 1; i < count; ++i) c[i].p->setParam(e.index, e.value);
            if (e.type == PluginEvent::StateDirty || e.type == PluginEvent::ParamsChanged) mirrorAt = nowMs() + 400;
        }
        return true;
    }

    std::string microtuning() const override { return on ? count > 1 ? "copies" : "mono" : c[0].p->microtuning(); }
    std::vector<std::string> tuningRoutes() override {
        auto v = c[0].p->tuningRoutes();
        auto at = std::find(v.begin(), v.end(), "mono");
        if (at != v.end()) v.insert(at, "copies");
        return v;
    }
    std::string tuning() const override { return route; }
    bool tuningVerified() const override { return d.tuningVerified; }
    bool setTuning(const std::string& t) override {
        bool many = t == "copies";
        if (!c[0].p->setTuning(many ? "mono" : t)) return false;
        for (int i = 1; i < count; ++i) c[i].p->setTuning("mono");
        reset();
        on = many;
        failed = false;
        ensure(offline ? 4 : 2);
        route = d.tuning = t;
        d.tuningVerified = false;
        return true;
    }
    double bendRange() const override { return c[0].p->bendRange(); }
    void setBendRange(double x) override { d.bendRange = x; for (int i = 0; i < count; ++i) c[i].p->setBendRange(x); }
};

}  // namespace

void setCopyReserve(uint64_t b) { gReserve = b; }

std::unique_ptr<IPlugin> withCopies(const PluginDesc& d, Creator create, std::string& err) {
    auto p = std::make_unique<Copies>(d, std::move(create));
    if (!p->open(err)) return nullptr;
    // Effects and instruments with a better way need none of this.
    auto routes = p->tuningRoutes();
    if (std::find(routes.begin(), routes.end(), "copies") == routes.end()) return p->takeFirst();
    return p;
}

}  // namespace mq::host
