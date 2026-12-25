// Tests for src/host with the plug-ins in tests/plugins.
//   hosttests --file PLUGIN
//   hosttests PLUGINROOT [PLUGINROOT32] [--only WORD] [--engine32 EXE]
// PLUGINROOT is the build folder that holds plugins/ and plugins-odd/.
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <thread>
#include "host/base.h"
#include "host/host.h"
#include "host/paramtext.h"
#include "host/util.h"
#include "host/voices.h"
#ifdef _WIN32
#include <windows.h>
#include <mmsystem.h>
#include <psapi.h>
#include <tlhelp32.h>
#endif

using namespace mq;
using host::endsWithNoCase;
using host::joinPath;

static int gFailed = 0, gChecks = 0;
static std::string gWhere;
#define CHECK(c) do { ++gChecks; if (!(c)) { ++gFailed; printf("FAIL %s:%d [%s] %s\n", __FILE__, __LINE__, gWhere.c_str(), #c); fflush(stdout); } } while (0)
#define CHECK_MSG(c, ...) do { ++gChecks; if (!(c)) { ++gFailed; printf("FAIL %s:%d [%s] %s: ", __FILE__, __LINE__, gWhere.c_str(), #c); printf(__VA_ARGS__); printf("\n"); fflush(stdout); } } while (0)

static std::string gRoot, gRoot32;
constexpr double kRate = 48000;
constexpr double kTau = 6.283185307179586;

static std::string plug(const char* fmt, const char* name, bool odd = false, bool x86 = false) {
#ifdef _WIN32
    const char* ext = !strcmp(fmt, "vst2") ? "dll" : fmt;
#else
    const char* ext = !strcmp(fmt, "vst2") ? "so" : fmt;
#endif
    return joinPath(x86 ? gRoot32 : gRoot, std::string(odd ? "plugins-odd/" : "plugins/") + fmt + "/test_" + fmt + "_" + name + "." + ext);
}

struct Player {
    IPlugin& p;
    int block;
    std::vector<float> l, r;
    TransportInfo t{kRate, 120, 0, 0, 0, 0, 0, 4, 4, true, false, false};
    std::vector<ParamEvent> params;
    std::vector<CcEvent> ccs;
    std::vector<float> input;  // mono, sent to both channels
    size_t inAt = 0;
    double longest = 0;        // ms spent in one process call
    Player(IPlugin& x, int b = 480) : p(x), block(b) {}
    void run(int blocks, std::vector<NoteEvent> notes = {}) {
        for (int k = 0; k < blocks; ++k) {
            std::vector<float> a(size_t(block), NAN), b(size_t(block), NAN), in(size_t(block), 0.f);
            for (int i = 0; i < block && inAt < input.size(); ++i) in[size_t(i)] = input[inAt++];
            const float* ip[] = {in.data(), in.data()};
            float* op[] = {a.data(), b.data()};
            ProcessData d{block, ip, op, 2, 2, notes.data(), int(notes.size()), params.data(), int(params.size()), ccs.data(), int(ccs.size()), &t};
            auto t0 = std::chrono::steady_clock::now();
            p.process(d);
            longest = std::max(longest, std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - t0).count());
            t.samplePos += block;
            t.ppqPos += block / kRate * 2;
            l.insert(l.end(), a.begin(), a.end());
            r.insert(r.end(), b.begin(), b.end());
            notes.clear();
            params.clear();
            ccs.clear();
        }
    }
};
static NoteEvent on(int id, int key, double cents, int frame = 0) { return {frame, NoteEvent::On, id, int16_t(key), 0.7f, float(cents), 0}; }
static NoteEvent off(int id, int key, int frame = 0) { return {frame, NoteEvent::Off, id, int16_t(key), 0, 0, 0}; }

static double hz(double key) { return 440 * std::pow(2, (key - 69) / 12); }
static void bin(const std::vector<float>& x, size_t from, size_t n, double f, double& re, double& im) {
    re = im = 0;
    for (size_t i = 0; i < n; ++i) { double w = 0.5 - 0.5 * std::cos(kTau * double(i) / double(n)), a = kTau * f * double(i) / kRate; re += w * x[from + i] * std::cos(a); im -= w * x[from + i] * std::sin(a); }
}
// Error in cents of the partial expected at f, from how its phase advances.
static double errorCents(const std::vector<float>& x, size_t from, double f, double* level = nullptr) {
    size_t n = 24000, hop = 4800;
    if (from + n + hop > x.size()) return 1e9;
    double a, b, c, d;
    bin(x, from, n, f, a, b);
    bin(x, from + hop, n, f, c, d);
    if (level) *level = std::sqrt(a * a + b * b) / double(n) * 4;
    double ph = std::atan2(d, c) - std::atan2(b, a) - std::fmod(kTau * f * double(hop) / kRate, kTau);
    ph = std::remainder(ph, kTau);
    return 1200 * std::log2(1 + ph / (kTau * double(hop) / kRate) / f);
}
static double peak(const std::vector<float>& x, size_t from = 0) { double m = 0; for (size_t i = from; i < x.size(); ++i) m = std::max(m, double(std::fabs(x[i]))); return m; }

static std::unique_ptr<IPlugin> load(const std::string& path, bool isolated, int block = 480) {
    std::string err;
    PluginDesc d;
    d.path = path;
    auto p = createPlugin(d, isolated, err);
    CHECK_MSG(p != nullptr, "%s: %s", path.c_str(), err.c_str());
    if (!p) return p;
    bool ok = p->prepare(kRate, block, err);
    CHECK_MSG(ok, "%s", err.c_str());
    p->setOffline(true);
    return p;
}

// ---- without any plug-in ----

struct Log final : host::VoiceSink {
    struct E { char k; int f, ch, key; double v; };
    std::vector<E> e;
    void on(int f, int ch, int key, float, int32_t, double c) override { e.push_back({'n', f, ch, key, c}); }
    void off(int f, int ch, int key, float, int32_t) override { e.push_back({'o', f, ch, key, 0}); }
    void tune(int f, int ch, int key, int32_t, double s) override { e.push_back({'t', f, ch, key, s}); }
    void bend(int f, int ch, double b) override { e.push_back({'b', f, ch, 0, b}); }
    void cc(int f, int ch, int c, float v) override { e.push_back({'c', f, ch, c, v}); }
};
static void testRouter() {
    gWhere = "router";
    using host::VoiceRouter;
    auto r = std::make_unique<VoiceRouter>();
    Log g;
    r->setup(VoiceRouter::Channels, 0xFDFF, 2);
    r->note(on(1, 60, 50), g);
    CHECK(g.e.size() == 2 && g.e[0].k == 'b' && g.e[0].v == 0.25 && g.e[1].k == 'n' && g.e[0].ch == g.e[1].ch);
    int first = g.e[1].ch;
    r->note(on(2, 60, 0), g);
    CHECK(g.e.back().k == 'n' && g.e.back().ch != first);
    // A released note may still ring: the next tunings must take other channels.
    r->note(off(1, 60), g);
    for (int i = 0; i < 12; ++i) {
        g.e.clear();
        r->note(on(10 + i, 62, 10 + i), g);
        r->note(off(10 + i, 62), g);
        for (auto& x : g.e) if (x.k == 'b') CHECK(x.ch != first);
    }
    // The same tuning comes back to a channel that has it, without a new bend.
    g.e.clear();
    r->note(on(40, 65, 50), g);
    CHECK(g.e.size() == 1 && g.e[0].k == 'n' && g.e[0].ch == first);
    // More voices than channels: every note-on still gets its bend first.
    r->setup(VoiceRouter::Channels, 0xFDFF, 2);
    g.e.clear();
    double bend[16] = {};
    int held = 0;
    for (int i = 0; i < 40; ++i) r->note(on(100 + i, 40 + i, i), g);
    int seen = 0;
    for (auto& x : g.e) {
        if (x.k == 'b') bend[x.ch] = x.v;
        if (x.k == 'n') { CHECK(x.ch != 9 && std::fabs(bend[x.ch] * 200 - seen++) < 1e-9); ++held; }
        if (x.k == 'o') --held;
    }
    CHECK(seen == 40 && held == 15);
    // Wheel adds to each voice's own tuning; pedals reach all channels.
    g.e.clear();
    r->controller({0, 0, 129, 0.5f}, g);
    CHECK(g.e.size() == 15);
    g.e.clear();
    r->controller({0, 0, 64, 1.f}, g);
    CHECK(g.e.size() == 15);
    // Per note.
    r->setup(VoiceRouter::PerNote, 0xFFFF, 2);
    g.e.clear();
    r->note(on(1, 64, -50), g);
    r->note(on(2, 64, 0), g);
    CHECK(g.e.size() == 4 && g.e[1].k == 't' && g.e[1].v == -0.5 && g.e[2].ch != g.e[0].ch);
    r->note({3, NoteEvent::Tune, 1, 64, 0, 25, 0}, g);
    CHECK(g.e.back().k == 't' && g.e.back().v == 0.25 && g.e.back().f == 3);
    g.e.clear();
    r->allOff(g);
    int offs = 0;
    for (auto& x : g.e) offs += x.k == 'o';
    CHECK(offs == 2);
}
static void testText() {
    gWhere = "text";
    double v;
    CHECK(host::numberIn("-6.5 dB", v) && v == -6.5);
    CHECK(host::numberIn("1.2 kHz", v) && std::fabs(v - 1200) < 1e-9);
    CHECK(!host::numberIn("Off", v));
    auto lin = [](double x) { char b[32]; snprintf(b, sizeof b, "%.1f %%", 100 * x); return std::string(b); };
    CHECK(host::searchText("37.5", 0, lin, v) && std::fabs(v - 0.375) < 0.001);
    CHECK(!host::searchText("140", 0, lin, v));
    CHECK(host::fromUnknown("caf\xc3\xa9", 32) == "caf\xc3\xa9");
    CHECK(host::toUtf8(host::toUtf16("\xd8\xb9\xd9\x88\xd8\xaf \xf0\x9d\x84\x9e").c_str(), 99) == "\xd8\xb9\xd9\x88\xd8\xaf \xf0\x9d\x84\x9e");
}

// The main thread may be inside the plug-in just when a note comes.
struct Busy final : host::HostedPlugin {
    std::vector<NoteEvent> got;
    int runs = 0, resets = 0;
    using HostedPlugin::gate;
    bool prepare(double, int, std::string&) override { prepared = true; return true; }
    void release() override {}
    void run(const ProcessData& p) noexcept override { ++runs; if (resetWanted.exchange(false) && played.exchange(false)) ++resets; got.insert(got.end(), p.notes, p.notes + p.noteCount); }
    int latency() const override { return 0; }
    double tailSeconds() const override { return 0; }
    std::vector<ParamInfo> params() override { return {}; }
    double getParam(uint32_t) override { return 0; }
    void setParam(uint32_t, double) override {}
    std::string paramText(uint32_t, double) override { return ""; }
    bool textToParam(uint32_t, const std::string&, double&) override { return false; }
    std::vector<std::string> presets() override { return {}; }
    int currentPreset() override { return -1; }
    bool loadPreset(int) override { return false; }
    bool saveState(std::vector<uint8_t>&) override { return false; }
    bool loadState(const uint8_t*, size_t) override { return false; }
    bool hasEditor() override { return false; }
    bool openEditor(const std::string&) override { return false; }
    void closeEditor() override {}
    std::string microtuning() const override { return "none"; }
};
static void testGate() {
    gWhere = "gate";
    Busy b;
    std::string err;
    b.prepare(kRate, 512, err);
    Player pl(b, 128);
    {
        host::GateLock l(b.gate);
        pl.run(1, {on(1, 60, 50, 100)});
        pl.run(1, {off(1, 60, 7), on(2, 62, 0, 9)});
    }
    CHECK(b.got.empty() && peak(pl.l) == 0);
    pl.run(1, {on(3, 64, 0, 5)});
    CHECK(b.got.size() == 4 && b.got[0].voiceId == 1 && b.got[0].frame == 0 && b.got[0].cents == 50 && b.got[2].voiceId == 2 && b.got[3].frame == 5);
    pl.run(1);
    CHECK(b.got.size() == 4);
    // A reset gets a block of its own before the next note, but only when needed.
    int before = b.runs;
    b.reset();
    pl.run(1, {on(4, 60, 0)});
    CHECK(b.runs == before + 2 && b.resets == 1);
    b.reset();
    pl.run(1);
    b.reset();
    pl.run(1, {on(5, 60, 0)});
    CHECK(b.runs == before + 4 && b.resets == 2);
}

// ---- with plug-ins ----

static void testPitch(const std::string& path, bool isolated, const char* tuning, bool choose = false) {
    gWhere = path + (isolated ? " isolated" : "");
    auto p = load(path, isolated);
    if (!p) return;
    if (choose) CHECK(p->setTuning(tuning));
    if (!strcmp(tuning, "copies")) {
        // More offsets at once than there are copies: the main thread adds some.
        Player warm(*p);
        for (int turn = 0; turn < 6; ++turn) {
            std::vector<NoteEvent> chord;
            for (int i = 0; i < 6; ++i) chord.push_back(on(200 + i, 60 + i, std::vector<double>{50, 0, -50, 33.3, -17, 25}[size_t(i)]));
            warm.run(1, chord);
            PluginEvent e;
            while (p->pollEvent(e)) {}
            p->reset();
        }
        warm.run(2);
    }
    CHECK_MSG(p->tuning() == tuning, "%s", p->tuning().c_str());
    CHECK(p->desc().instrument);
    struct { int key; double cents; } notes[] = {{60, 50}, {62, 0}, {64, -50}, {67, 33.3}, {69, -17}, {71, 50}, {76, -50}};
    Player pl(*p);
    // Starts overlap and fall inside blocks; some notes come and go in between.
    pl.run(4);
    int id = 1;
    for (auto& n : notes) { pl.run(3, {on(id, n.key, n.cents, 100 + id)}); ++id; }
    pl.run(3, {on(50, 74, 25)});
    pl.run(3, {off(50, 74)});
    pl.run(20);
    size_t from = pl.l.size();
    pl.run(70);
    double worst = 0;
    for (auto& n : notes) {
        double level, e = errorCents(pl.l, from, hz(n.key + n.cents / 100), &level);
        CHECK_MSG(level > 0.05, "key %d is missing: %g", n.key, level);
        worst = std::max(worst, std::fabs(e));
    }
    CHECK_MSG(worst < 1, "%.3f cents", worst);
    // Wheel up a quarter of the way is +50 cents for everybody.
    pl.ccs = {{0, 0, 129, 0.25f}};
    pl.run(4);
    from = pl.l.size();
    pl.run(70);
    double bent = 0;
    for (auto& n : notes) bent = std::max(bent, std::fabs(errorCents(pl.l, from, hz(n.key + 0.5 + n.cents / 100))));
    CHECK_MSG(bent < 1, "%.3f cents with the wheel", bent);
    // One voice glides alone.
    pl.ccs = {{0, 0, 129, 0.f}};
    pl.run(2, {{0, NoteEvent::Tune, 2, 62, 0, 50, 0}});
    from = pl.l.size();
    pl.run(70);
    CHECK(std::fabs(errorCents(pl.l, from, hz(62.5))) < 1 && std::fabs(errorCents(pl.l, from, hz(60.5))) < 1);
    p->reset();
    pl.run(60);
    CHECK(peak(pl.l, pl.l.size() - 4800) < 1e-3);
    printf("  %-70s %-10s worst %.4f cents, bent %.4f\n", gWhere.substr(gWhere.size() > 70 ? gWhere.size() - 70 : 0).c_str(), p->tuning().c_str(), worst, bent);
}

static void testParams(const std::string& path, bool isolated) {
    gWhere = path + (isolated ? " isolated" : "");
    auto p = load(path, isolated);
    if (!p) return;
    auto info = p->params();
    CHECK(info.size() >= 2 && info[0].name == "Volume" && info[1].name == "Mode");
    for (auto& i : info) CHECK_MSG(i.name.find("MIDI CC") == std::string::npos, "%s", i.name.c_str());
    if (info.size() < 2) return;
    CHECK(p->paramText(0, 0.5) == "0.0 dB");
    CHECK(p->paramText(1, 1) == "Soft");
    CHECK(std::fabs(p->getParam(0) - 0.5) < 1e-6);
    double v = -1;
    CHECK(p->textToParam(0, "-6", v) && std::fabs(v - 0.25) < 0.01);
    if (p->desc().format != "vst2") CHECK(p->textToParam(1, "Medium", v) && std::fabs(v - 0.5) < 1e-6);
    // Set while nothing plays, and read back at once.
    p->setParam(0, 0.8);
    CHECK_MSG(std::fabs(p->getParam(0) - 0.8) < 1e-6, "%g", p->getParam(0));
    p->setParam(1, 0.5);
    CHECK(std::fabs(p->getParam(1) - 0.5) < 1e-6);
    std::vector<uint8_t> st;
    CHECK(p->saveState(st) && !st.empty());
    auto q = load(path, isolated);
    if (!q) return;
    CHECK(q->loadState(st.data(), st.size()));
    CHECK_MSG(std::fabs(q->getParam(0) - 0.8) < 1e-6, "%g", q->getParam(0));
    CHECK(std::fabs(q->getParam(1) - 0.5) < 1e-6);
    std::vector<uint8_t> again;
    CHECK(q->saveState(again) && again == st);
    std::vector<uint8_t> junk(200, 0x5A);
    CHECK(!q->loadState(junk.data(), q->desc().format == "clap" ? 3 : junk.size()));
    CHECK(!q->loadState(st.data(), std::min<size_t>(10, st.size())));
    // Automation: heard at its frame, and visible afterwards.
    Player pl(*q);
    pl.params = {{0, 0, 0.0}, {240, 0, 0.5}};
    if (!q->desc().instrument) {
        q->setParam(1, 0);
        pl.input.assign(4800, 0.5f);
        pl.run(1);
        if (q->latency() == 0 && q->desc().format != "vst2") CHECK_MSG(pl.l[200] == 0 && pl.l[300] == 0.5f, "%g %g", pl.l[200], pl.l[300]);
    } else pl.run(1);
    host::idle();
    CHECK_MSG(std::fabs(q->getParam(0) - 0.5) < 1e-6, "%g", q->getParam(0));
    if (q->desc().format != "clap") {
        auto names = q->presets();
        CHECK(names.size() == 3 && names[1] == "Second");
        CHECK(q->loadPreset(1) && q->currentPreset() == 1);
        CHECK(std::fabs(q->getParam(0) - 0.25) < 1e-6);
    }
    for (int i = 0; i < 10; ++i) { host::idle(); host::waitMain(10); }
    for (auto& i : q->params()) {
        if (i.name == "Broken rules" || i.name == "Wrong thread") CHECK_MSG(q->getParam(i.index) == 0, "%s %s", i.name.c_str(), q->paramText(i.index, q->getParam(i.index)).c_str());
        if (i.name == "Timer ticks" || (i.name == "Messages" && !strstr(path.c_str(), "single"))) CHECK_MSG(q->getParam(i.index) > 0, "%s", i.name.c_str());
    }
}

static void testLatency(const std::string& path, bool isolated, bool buffered) {
    gWhere = path + (isolated ? " isolated" : "") + (buffered ? " buffered" : "");
    host::setBridgeBuffered(buffered);
    auto p = load(path, isolated);
    host::setBridgeBuffered(false);
    if (!p) return;
    int want = 256 + (buffered ? 480 : 0);
    CHECK_MSG(p->latency() == want, "%d", p->latency());
    Player pl(*p);
    pl.input.assign(100, 0.f);
    for (int i = 0; i < 4000; ++i) pl.input.push_back(float(i % 97) / 97);
    auto in = pl.input;
    for (int b : {480, 1, 37, 480, 200, 480, 480, 480, 480, 480, 480}) { pl.block = b; pl.run(1); }
    size_t bad = 0;
    for (size_t i = 0; i + size_t(want) < pl.l.size(); ++i) bad += pl.l[i + size_t(want)] != (i < in.size() ? in[i] : 0.f);
    CHECK_MSG(bad == 0, "%zu samples differ", bad);
    if (p->desc().format == "vst3") {
        p->setParam(1, 1);
        bool told = false;
        for (int i = 0; i < 50 && !told; ++i) { host::idle(); host::waitMain(10); PluginEvent e; while (p->pollEvent(e)) told |= e.type == PluginEvent::LatencyChanged; }
        CHECK(told && p->latency() == want + 256);
    }
}

static void testLimits(const std::string& path) {
    gWhere = path + " limits";
    host::setCopyReserve(~uint64_t(0) >> 1);
    PluginDesc d;
    d.path = path;
    d.tuning = "copies";
    std::string err;
#ifdef _WIN32
    auto p = createPlugin(d, false, err);
    CHECK(p != nullptr);
    if (p) {
        PluginEvent e;
        bool told = false;
        while (p->pollEvent(e)) told |= e.type == PluginEvent::Notice && e.text == "copies_memory";
        CHECK(told && p->microtuning() == "mono");
        p->prepare(kRate, 480, err);
        Player pl(*p);
        pl.run(10, {on(1, 60, 50)});
        CHECK(peak(pl.l) > 0.01);
    }
#endif
    host::setCopyReserve(uint64_t(1) << 30);
}

static void testTuning(const std::string& path, const char* route, double range, bool verified) {
    gWhere = path;
    PluginDesc d;
    d.path = path;
    auto m = host::measureTuning(d);
    CHECK_MSG(m.tuning == route && std::fabs(m.bendRange - range) < 0.01 && m.tuningVerified == verified, "%s range %g verified %d", m.tuning.c_str(), m.bendRange, m.tuningVerified);
}

static void testTrouble(const std::string& path, double value, const char* what) {
#ifdef _WIN32
    gWhere = path + " " + what;
    auto p = load(path, true);
    if (!p) return;
    p->setOffline(false);
    Player pl(*p);
    pl.run(5, {on(1, 60, 0)});
    CHECK(peak(pl.l) > 0.01);
    uint32_t index = 0;
    for (auto& i : p->params()) if (i.name == "Trouble") index = i.index;
    pl.params = {{0, index, value}};
    pl.longest = 0;
    bool told = false;
    int64_t t0 = host::nowMs();
    int blocks = 0;
    while (!told && host::nowMs() - t0 < 10000) {
        pl.run(1);
        ++blocks;
        host::idle();
        host::waitMain(5);
        PluginEvent e;
        while (p->pollEvent(e)) told |= e.type == PluginEvent::Crashed;
    }
    CHECK(told && !p->alive());
    pl.run(2);
    CHECK(peak(pl.l, pl.l.size() - 960) == 0);
    CHECK_MSG(pl.longest < 60, "one block took %.1f ms", pl.longest);
    // Nothing on a dead plug-in may block or crash.
    std::vector<uint8_t> st;
    CHECK(!p->saveState(st));
    p->setParam(0, 0.5);
    p->closeEditor();
    CHECK(p->latency() >= 0);
    printf("  %s: noticed after %d ms, longest block %.1f ms\n", what, int(host::nowMs() - t0), pl.longest);
#endif
}

// A plug-in that stands still for a moment: what was played meanwhile is not
// forgotten, and nothing hangs afterwards.
static void testStall(const std::string& path) {
#ifdef _WIN32
    gWhere = path + " stall";
    auto p = load(path, true, 256);
    if (!p) return;
    p->setOffline(false);
    uint32_t index = 0;
    for (auto& i : p->params()) if (i.name == "Trouble") index = i.index;
    Player pl(*p, 256);
    auto pace = [&](int n) { for (int i = 0; i < n; ++i) { pl.run(1); host::idle(); Sleep(5); } };
    pl.run(1, {on(1, 60, 0)});
    pace(10);
    pl.params = {{0, index, 0.3}};
    pace(60);                       // the ring of blocks is full by now
    pl.run(1, {on(2, 67, 50)});
    pl.run(1, {off(1, 60)});
    pace(300);
    size_t from = pl.l.size();
    pl.run(120);
    double lv = 0, gone = 0;
    double e = errorCents(pl.l, from, hz(67.5), &lv);
    errorCents(pl.l, from, hz(60), &gone);
    CHECK_MSG(lv > 0.01 && std::fabs(e) < 1 && gone < 0.001, "level %g, %g cents, the released one %g", lv, e, gone);
    CHECK(p->alive());
#endif
}

static void testScan(const std::string& cache) {
    gWhere = "scan";
    auto run = [&](bool rescan, std::vector<PluginDesc>& found, std::vector<host::Scanner::Failure>& bad) {
        auto s = host::Scanner::create();
        s->timeoutMs = 8000;
        bool done = false;
        int seen = 0;
        s->onProgress = [&](const host::Scanner::Progress&) { ++seen; };
        s->onDone = [&](const std::vector<PluginDesc>& f, const std::vector<host::Scanner::Failure>& b) { found = f; bad = b; done = true; };
        std::vector<std::string> roots{joinPath(gRoot, "plugins"), joinPath(gRoot, "plugins-odd")};
        if (!gRoot32.empty()) { roots.push_back(joinPath(gRoot32, "plugins")); roots.push_back(joinPath(gRoot32, "plugins-odd")); }
        CHECK(s->start(roots, rescan, cache));
        CHECK(!s->start(roots, rescan, cache));
        int64_t t0 = host::nowMs();
        while (!done && host::nowMs() - t0 < 600000) { s->poll(); host::waitMain(20); }
        CHECK(done && seen > 0);
        return int(host::nowMs() - t0);
    };
    std::vector<PluginDesc> a, b;
    std::vector<host::Scanner::Failure> fa, fb;
    int t1 = run(true, a, fa), t2 = run(false, b, fb);
    int roots = gRoot32.empty() ? 1 : 2;
    CHECK_MSG(fa.size() == size_t(6 * roots), "%zu failures", fa.size());
    for (auto& f : fa) {
        bool hang = f.path.find("hangload") != std::string::npos, crash = f.path.find("crashload") != std::string::npos;
        CHECK_MSG(hang || crash, "%s: %s", f.path.c_str(), f.reason.c_str());
        CHECK_MSG(f.reason == (hang ? "it did not answer in time" : "it crashed while being checked"), "%s: %s", f.path.c_str(), f.reason.c_str());
    }
    CHECK(a.size() == b.size() && fa.size() == fb.size());
    CHECK_MSG(t2 < 3000, "%d ms from the cache", t2);
    int slow = 0;
    for (auto& d : a) {
        slow += d.name.find("slowload") != std::string::npos;
        if (d.name.find("sine") != std::string::npos) CHECK_MSG(d.instrument && d.tuningVerified && d.vendor == "Maqamusic tests", "%s %s %d", d.path.c_str(), d.tuning.c_str(), d.tuningVerified);
        if (d.name.find("gain") != std::string::npos) CHECK(d.effect && !d.instrument);
    }
    CHECK(slow == 3 * roots);
    printf("  scan: %zu found, %zu failed, %d ms, then %d ms from the cache\n", a.size(), fa.size(), t1, t2);
}

#ifdef _WIN32
static HWND findWindow(const wchar_t* title) { return FindWindowW(L"MaqamusicPluginWindow", title); }
static bool spin(IPlugin& p, PluginEvent::Type want, int ms) {
    int64_t t0 = host::nowMs();
    while (host::nowMs() - t0 < ms) {
        host::idle();
        PluginEvent e;
        while (p.pollEvent(e)) if (e.type == want) return true;
        host::waitMain(10);
    }
    return false;
}
static void testEditor(const std::string& path, bool isolated) {
    gWhere = path + (isolated ? " isolated" : "");
    // Something to come back to, like the studio window.
    HWND home = CreateWindowExW(0, L"STATIC", L"Home", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 0, 0, 200, 100, nullptr, nullptr, nullptr, nullptr);
    SetForegroundWindow(home);
    auto p = load(path, isolated);
    if (!p) return;
    CHECK(p->hasEditor());
    const wchar_t* title = L"Oud \x0639\x0648\x062F, Maqamusic";
    for (int way = 0; way < 3; ++way) {
        CHECK(p->openEditor("Oud \xd8\xb9\xd9\x88\xd8\xaf, Maqamusic"));
        for (int i = 0; i < 10; ++i) { host::idle(); host::waitMain(10); }
        HWND w = findWindow(title);
        CHECK(w && IsWindowVisible(w));
        if (!w) break;
        HWND child = GetWindow(w, GW_CHILD);
        CHECK(child != nullptr);
        RECT r;
        GetClientRect(w, &r);
        bool v3 = p->desc().format == "vst3";
        CHECK_MSG(r.right == (v3 ? 400 : 320) && r.bottom == (v3 ? 150 : 120), "%ld x %ld", r.right, r.bottom);
        GUITHREADINFO gi{};
        gi.cbSize = sizeof gi;
        GetGUIThreadInfo(GetWindowThreadProcessId(w, nullptr), &gi);
        CHECK_MSG(gi.hwndFocus == child, "the plug-in's view has no focus");
        if (way == 0) PostMessageW(child, WM_KEYDOWN, VK_ESCAPE, 1);
        if (way == 1) PostMessageW(child, WM_SYSKEYDOWN, VK_F4, 1 | 1 << 29);
        if (way == 2) PostMessageW(w, WM_CLOSE, 0, 0);
        CHECK_MSG(spin(*p, PluginEvent::EditorClosed, 3000), "way %d", way);
        CHECK(!findWindow(title));
        CHECK_MSG(GetForegroundWindow() == home, "way %d", way);
    }
    CHECK(p->openEditor("Again"));
    p.reset();  // with the window open
    for (int i = 0; i < 5; ++i) { host::idle(); host::waitMain(10); }
    CHECK(!findWindow(L"Again"));
    DestroyWindow(home);
}
// The audio thread at real speed, while the main thread bothers the plug-in.
static void testRealtime(const std::string& path) {
    gWhere = path + " real time";
    auto p = load(path, true, 256);
    if (!p) return;
    p->setOffline(false);
    std::atomic<bool> stop{false};
    int silent = 0, total = 0;
    double longest = 0;
    std::thread th([&] {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        timeBeginPeriod(1);
        Player pl(*p, 256);
        pl.run(1, {on(1, 60, 50)});
        auto next = std::chrono::steady_clock::now();
        while (!stop) {
            size_t at = pl.l.size();
            pl.run(1);
            ++total;
            if (peak(pl.l, at) == 0) ++silent;
            next += std::chrono::microseconds(5333);
            std::this_thread::sleep_until(next);
        }
        longest = pl.longest;
    });
    int64_t t0 = host::nowMs();
    int n = 0;
    while (host::nowMs() - t0 < 4000) { p->getParam(0); p->setParam(0, 0.4 + 0.01 * (n++ % 10)); host::idle(); host::waitMain(5); }
    stop = true;
    th.join();
    CHECK_MSG(silent * 20 < total, "%d of %d blocks silent", silent, total);
    printf("  real time: %d of %d blocks late, longest %.2f ms\n", silent, total, longest);
}
#endif

#ifdef _WIN32
// What a process of its own costs: the time all plug-ins of a block take together
// at real speed, and how many of their answers came too late. No latency is added.
static void testCost(const std::string& path, int many, bool isolated, int block, int busy) {
    gWhere = path + (isolated ? " isolated" : "");
    std::vector<std::unique_ptr<IPlugin>> ps;
    for (int i = 0; i < many; ++i) {
        ps.push_back(load(path, isolated, block));
        if (!ps.back()) return;
        ps.back()->setOffline(false);
        CHECK(ps.back()->latency() == 0);
    }
    // Private memory of the bridge processes, our children.
    double mb = 0;
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    PROCESSENTRY32W pe{};
    pe.dwSize = sizeof pe;
    for (BOOL ok = Process32FirstW(snap, &pe); ok; ok = Process32NextW(snap, &pe)) {
        if (pe.th32ParentProcessID != GetCurrentProcessId()) continue;
        HANDLE h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pe.th32ProcessID);
        PROCESS_MEMORY_COUNTERS_EX c{};
        if (h && K32GetProcessMemoryInfo(h, reinterpret_cast<PROCESS_MEMORY_COUNTERS*>(&c), sizeof c)) mb += double(c.PrivateUsage) / 1048576 / many;
        if (h) CloseHandle(h);
    }
    CloseHandle(snap);
    std::atomic<bool> stop{false};
    std::vector<std::thread> load;
    for (int i = 0; i < busy; ++i) load.emplace_back([&] { volatile double x = 1; while (!stop) x = std::sqrt(x + 1); });
    std::vector<double> ms;
    int late = 0;
    std::thread th([&] {
        SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        timeBeginPeriod(1);
        std::vector<std::unique_ptr<Player>> pl;
        for (auto& p : ps) pl.push_back(std::make_unique<Player>(*p, block));
        for (auto& x : pl) x->run(1, {on(1, 60, 50)});
        auto next = std::chrono::steady_clock::now();
        for (int i = 0; i < 5000; ++i) {
            double sum = 0;
            for (auto& x : pl) {
                x->l.clear();
                x->r.clear();
                x->longest = 0;
                x->run(1);
                sum += x->longest;
                late += peak(x->l) == 0;
            }
            ms.push_back(sum);
            next += std::chrono::microseconds(int64_t(block / kRate * 1e6));
            std::this_thread::sleep_until(next);
        }
    });
    th.join();
    stop = true;
    for (auto& t : load) t.join();
    std::sort(ms.begin(), ms.end());
    double limit = block / kRate * 1000;
    size_t over = size_t(ms.end() - std::upper_bound(ms.begin(), ms.end(), limit));
    printf("  cost %2d x %-12s block %3d of %.2f ms, %d busy threads: median %.3f, 99%% %.3f, 99.9%% %.3f, longest %.3f ms; over the block %zu of %zu; late answers %d of %zu; %.1f MB each\n",
           many, !isolated ? "same process" : path.find("32") != std::string::npos ? "32 bit" : "64 bit", block, limit, busy,
           ms[ms.size() / 2], ms[ms.size() * 99 / 100], ms[ms.size() * 999 / 1000], ms.back(), over, ms.size(), late, ms.size() * size_t(many),
           mb);
    fflush(stdout);
}
#endif

// Any plug-in at all: says what the host makes of it. For trying real ones.
static void lookAt(const std::string& path, bool isolated) {
    gWhere = path + (isolated ? " isolated" : "");
    std::vector<PluginDesc> found;
    bool done = false;
    auto s = host::Scanner::create();
    s->onDone = [&](const std::vector<PluginDesc>& f, const std::vector<host::Scanner::Failure>& b) { found = f; for (auto& x : b) printf("  failed: %s: %s\n", x.path.c_str(), x.reason.c_str()); done = true; };
    int64_t t0 = host::nowMs();
    s->start({path}, true, "");
    while (!done) { s->poll(); host::waitMain(20); }
    printf("  scanned in %d ms\n", int(host::nowMs() - t0));
    CHECK(!found.empty());
    for (auto& d : found) {
        printf("  %s, %s %s, %s, %d bit, %s, tuning %s%s, bend range %g\n", d.name.c_str(), d.vendor.c_str(), d.version.c_str(), d.format.c_str(), d.bits, d.category.c_str(), d.tuning.c_str(), d.tuningVerified ? "" : " (unverified)", d.bendRange);
        std::string err;
        t0 = host::nowMs();
        auto p = createPlugin(d, isolated, err);
        CHECK_MSG(p != nullptr, "%s", err.c_str());
        if (!p) continue;
        CHECK_MSG(p->prepare(kRate, 512, err), "%s", err.c_str());
        printf("  loaded in %d ms, latency %d, tail %g s\n", int(host::nowMs() - t0), p->latency(), p->tailSeconds());
        p->setOffline(true);
        // The very first note after loading, as at the start of a render.
        if (d.instrument) {
            Player pl(*p, 512);
            pl.run(1, {on(1, 60, 0)});
            pl.run(60);
            double early = 0, late = 0;
            for (size_t i = 0; i < pl.l.size(); ++i) (i < 9600 ? early : late) = std::max(double(std::fabs(pl.l[i])), i < 9600 ? early : late);
            CHECK_MSG(late > 0.02 * early && early > 1e-4, "the first note does not last: %g then %g", early, late);
            pl.run(100, {off(1, 60)});
        }
        for (int i = 0; i < 30; ++i) { host::idle(); host::waitMain(10); }
        auto ps = p->params();
        int shown = 0;
        for (auto& i : ps) if (!i.hidden && shown < 5) { double v = p->getParam(i.index); printf("    %s = %s\n", i.name.c_str(), p->paramText(i.index, v).c_str()); ++shown; }
        auto names = p->presets();
        printf("  %zu parameters, %zu presets%s%s\n", ps.size(), names.size(), names.empty() ? "" : ", first ", names.empty() ? "" : names[0].c_str());
        if (d.instrument) {
            Player pl(*p, 512);
            pl.run(1, {on(1, 60, 50)});
            pl.run(4, {on(2, 65, 0)});
            pl.run(80, {on(3, 69, -50)});
            CHECK_MSG(peak(pl.l) > 1e-4, "silent: %g", peak(pl.l));
            printf("    route in use %s, %s\n", p->tuning().c_str(), p->microtuning().c_str());
            for (auto& n : {std::pair<int, double>{60, 60.5}, {65, 65}, {69, 68.5}}) { double lv, e = errorCents(pl.l, 12000, hz(n.second), &lv); printf("    key %d wanted at %.2f: %.2f cents off, level %.4f\n", n.first, n.second, e, lv); }
        }
        std::vector<uint8_t> a;
        CHECK(p->saveState(a));
        auto q = createPlugin(d, isolated, err);
        CHECK(q && q->loadState(a.data(), a.size()));
        size_t differ = 0, compared = 0;
        if (q) { q->prepare(kRate, 512, err); for (auto& i : ps) if (++compared <= 300 && std::fabs(p->getParam(i.index) - q->getParam(i.index)) > 1e-4) { ++differ; if (differ < 5) printf("    differs after loading: %s\n", i.name.c_str()); } }
        printf("  state %zu bytes, %zu parameters differ after loading it\n", a.size(), differ);
        if (p->hasEditor() && host::envVar("MAQAM_NO_EDITOR").empty()) {
            t0 = host::nowMs();
            CHECK(p->openEditor("Look " + d.name));
            printf("  editor opened in %d ms\n", int(host::nowMs() - t0));
            fflush(stdout);
            int turns = 0;
            for (t0 = host::nowMs(); host::nowMs() - t0 < 1000; ++turns) { host::idle(); host::waitMain(10); }
            t0 = host::nowMs();
            p->closeEditor();
            printf("  %d turns of the message loop, closed in %d ms\n", turns, int(host::nowMs() - t0));
            fflush(stdout);
        }
        CHECK(p->alive());
        q.reset();
        p.reset();
        printf("  unloaded\n");
        fflush(stdout);
    }
}

int main(int argc, char** argv) {
    int r = host::subcommand(argc, argv);
    if (r >= 0) return r;
    host::init();
    std::string only, file;
    for (int i = 1; i < argc; ++i) {
        std::string a = argv[i];
        if (a == "--only" && i + 1 < argc) only = argv[++i];
        else if (a == "--file" && i + 1 < argc) file = argv[++i];
        else if (a == "--engine32" && i + 1 < argc) host::setBridgeExecutable(32, argv[++i]);
        else if (gRoot.empty()) gRoot = a;
        else gRoot32 = a;
    }
    auto want = [&](const char* s) { return only.empty() || only == s; };
    if (!file.empty() && only == "tuning") {  // in this process, for looking at it
        PluginDesc d;
        d.path = file;
        std::string err;
        auto p = createPlugin(d, false, err);
        CHECK_MSG(p != nullptr, "%s", err.c_str());
        if (!p) return 1;
        auto m = host::measureTuningOf(*p);
        printf("%s: %s, range %g, %s\n", m.name.c_str(), m.tuning.c_str(), m.bendRange, m.tuningVerified ? "verified" : "unverified");
        return 0;
    }
    if (!file.empty()) {
        lookAt(file, false);
        lookAt(file, true);
        printf("%d checks, %d failed\n", gChecks, gFailed);
        return gFailed != 0;
    }
    if (want("unit")) { testRouter(); testText(); testGate(); }
    if (gRoot.empty()) { printf("%d checks, %d failed\n", gChecks, gFailed); return gFailed != 0; }
    const std::vector<std::tuple<const char*, const char*, const char*>> good = {
        {"vst2", "sine", "bend"}, {"vst2", "oldmain", "bend"}, {"clap", "sine", "expression"}, {"clap", "both", "expression"},
        {"vst3", "sine", "expression"}, {"vst3", "single", "bend"}, {"vst3", "both", "expression"}};
#ifdef _WIN32
    const bool canIsolate = true;
#else
    const bool canIsolate = false;
#endif
    for (int x86 = 0; x86 <= (gRoot32.empty() ? 0 : 1); ++x86)
        for (int iso = x86; iso <= (canIsolate ? 1 : 0); ++iso) {
            for (auto& g : good) {
                std::string path = plug(std::get<0>(g), std::get<1>(g), false, x86);
                if (want("pitch")) testPitch(path, iso, std::get<2>(g));
                if (want("params")) testParams(path, iso);
            }
            for (const char* f : {"vst2", "vst3", "clap"}) {
                // Overlapping offsets where one instance can only bend everything.
                if (want("pitch")) for (const char* r : {"copies", "mpe"}) testPitch(plug(f, !strcmp(r, "mpe") ? "mpe" : "globalbend", true, x86), iso, r, true);
                if (want("params")) testParams(plug(f, "gain", false, x86), iso);
                if (want("latency")) { testLatency(plug(f, "latency", false, x86), iso, false); if (iso) testLatency(plug(f, "latency", false, x86), iso, true); }
#ifdef _WIN32
                if (want("editor")) testEditor(plug(f, "sine", false, x86), iso);
#endif
            }
        }
    for (int x86 = 0; x86 <= (gRoot32.empty() ? 0 : 1); ++x86) {
        if (want("tuning")) {
            testTuning(plug("vst2", "sine", false, x86), "bend", 2, true);
            testTuning(plug("vst2", "range12", true, x86), "bend", 12, true);
            testTuning(plug("vst2", "globalbend", true, x86), "copies", 2, true);
            testTuning(plug("vst2", "onechannel", true, x86), "copies", 2, true);
            testTuning(plug("vst2", "detune", true, x86), "noteon", 2, true);
            testTuning(plug("vst2", "deaf", true, x86), "none", 2, true);
            testTuning(plug("vst2", "pluck", true, x86), "bend", 2, true);
            testTuning(plug("vst2", "silent", true, x86), "bend", 2, false);
            testTuning(plug("vst2", "noise", true, x86), "bend", 2, false);
            testTuning(plug("clap", "both", false, x86), "expression", 2, true);
            testTuning(plug("clap", "globalbend", true, x86), "copies", 2, true);
            for (const char* f : {"vst2", "vst3", "clap"}) testTuning(plug(f, "mpe", true, x86), "mpe", 48, true);
            testTuning(plug("clap", "bendonly", true, x86), "bend", 2, true);
            testTuning(plug("vst3", "both", false, x86), "expression", 2, true);
            testTuning(plug("vst3", "bendonly", true, x86), "bend", 2, true);
            testTuning(plug("vst3", "globalbend", true, x86), "copies", 2, true);
            testTuning(plug("vst3", "noteononly", true, x86), "noteon", 2, true);
            testTuning(plug("vst3", "deaf", true, x86), "none", 2, true);
        }
        if (want("trouble")) for (const char* f : {"vst2", "vst3", "clap"}) {
            testTrouble(plug(f, "trouble", true, x86), 0.7, "crash");
            testTrouble(plug(f, "trouble", true, x86), 1.0, "hang");
            testStall(plug(f, "trouble", true, x86));
        }
#ifdef _WIN32
        if (want("realtime")) for (const char* f : {"vst2", "vst3", "clap"}) testRealtime(plug(f, "sine", false, x86));
#endif
    }
#ifdef _WIN32
    if (only == "cost") {  // numbers for people, not a pass or fail; takes minutes
        int cores = int(std::thread::hardware_concurrency());
        for (int busy : {0, cores}) for (int block : {128, 480}) {
            testCost(plug("vst2", "sine"), 10, false, block, busy);
            for (int many : {1, 4, 10}) testCost(plug("vst2", "sine"), many, true, block, busy);
            if (!gRoot32.empty()) testCost(plug("vst2", "sine", false, true), 4, true, block, busy);
        }
    }
#endif
    if (want("tuning")) testLimits(plug("vst2", "globalbend", true));
    if (want("scan")) testScan(joinPath(gRoot, "scan-cache.json"));
    printf("%d checks, %d failed\n", gChecks, gFailed);
    return gFailed != 0;
}
