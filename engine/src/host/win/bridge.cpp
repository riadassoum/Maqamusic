// The bridge: a plug-in in a process of its own, for 32-bit plug-ins and for
// any the user does not trust. Audio goes through shared memory, everything
// else through a pair of pipes with numbered messages.
#include "host/bridge.h"
#include <windows.h>
#include <avrt.h>
#include <mmsystem.h>
#include <condition_variable>
#include <map>
#include "host/base.h"
#include "host/descjson.h"
#include "host/host.h"
#include "host/process.h"

namespace mq::host {
using nlohmann::json;
namespace {

std::atomic<bool> gBuffered{false};

struct Handle {
    HANDLE h = nullptr;
    Handle() = default;
    explicit Handle(HANDLE x) : h(x == INVALID_HANDLE_VALUE ? nullptr : x) {}
    ~Handle() { close(); }
    Handle(const Handle&) = delete;
    Handle& operator=(const Handle&) = delete;
    void close() { if (h) CloseHandle(h); h = nullptr; }
    operator HANDLE() const { return h; }
};

bool readAll(HANDLE h, void* p, size_t n) {
    auto* b = static_cast<uint8_t*>(p);
    while (n) {
        DWORD got = 0;
        if (!ReadFile(h, b, DWORD(std::min<size_t>(n, 1 << 20)), &got, nullptr) || !got) return false;
        b += got;
        n -= got;
    }
    return true;
}
bool writeAll(HANDLE h, const void* p, size_t n) {
    auto* b = static_cast<const uint8_t*>(p);
    while (n) {
        DWORD put = 0;
        if (!WriteFile(h, b, DWORD(std::min<size_t>(n, 1 << 20)), &put, nullptr) || !put) return false;
        b += put;
        n -= put;
    }
    return true;
}

struct Msg { json j; std::vector<uint8_t> bin; };
// [json length][binary length][json][binary]
bool sendMsg(HANDLE h, std::mutex& m, const json& j, const std::vector<uint8_t>& bin = {}) {
    std::string t = dump(j);
    uint32_t head[2] = {uint32_t(t.size()), uint32_t(bin.size())};
    std::vector<uint8_t> all(8 + t.size() + bin.size());
    memcpy(all.data(), head, 8);
    memcpy(all.data() + 8, t.data(), t.size());
    if (!bin.empty()) memcpy(all.data() + 8 + t.size(), bin.data(), bin.size());
    std::lock_guard<std::mutex> l(m);
    return writeAll(h, all.data(), all.size());
}
bool recvMsg(HANDLE h, Msg& out) {
    uint32_t head[2];
    if (!readAll(h, head, 8) || head[0] > (1u << 28) || head[1] > (1u << 30)) return false;
    std::string t(head[0], 0);
    out.bin.resize(head[1]);
    if (!readAll(h, &t[0], t.size()) || !readAll(h, out.bin.data(), out.bin.size())) return false;
    out.j = json::parse(t, nullptr, false);
    return !out.j.is_discarded();
}

std::wstring wide(const std::string& s) { auto u = toUtf16(s); return std::wstring(u.begin(), u.end()); }

HANDLE killWithUs() {
    static HANDLE job = [] {
        HANDLE j = CreateJobObjectW(nullptr, nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION i{};
        i.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
        if (j) SetInformationJobObject(j, JobObjectExtendedLimitInformation, &i, sizeof i);
        return j;
    }();
    return job;
}

// Starts exe with exactly these handles inherited. Anything more would leak: a
// bridge holding the engine's stdout would keep it open after the engine died.
bool spawn(const std::string& exe, const std::wstring& args, std::vector<HANDLE> inherit, HANDLE out, wchar_t* desktop, PROCESS_INFORMATION& pi) {
    for (auto h : inherit) SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
    std::vector<uint8_t> mem(size);
    STARTUPINFOEXW si{};
    si.StartupInfo.cb = sizeof si;
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdOutput = out;
    si.StartupInfo.lpDesktop = desktop;
    si.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(mem.data());
    bool list = InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, &size) &&
                UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherit.data(), inherit.size() * sizeof(HANDLE), nullptr, nullptr);
    std::wstring cmd = L"\"" + wide(exe) + L"\" " + args;
    std::vector<wchar_t> buf(cmd.begin(), cmd.end());
    buf.push_back(0);
    BOOL ok = list && CreateProcessW(wide(exe).c_str(), buf.data(), nullptr, nullptr, TRUE, CREATE_SUSPENDED | CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT, nullptr, nullptr, &si.StartupInfo, &pi);
    if (list) DeleteProcThreadAttributeList(si.lpAttributeList);
    for (auto h : inherit) SetHandleInformation(h, HANDLE_FLAG_INHERIT, 0);
    if (!ok) return false;
    if (HANDLE j = killWithUs()) AssignProcessToJobObject(j, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    return true;
}
std::mutex gSpawn;  // handles are inheritable for a moment

// ---- engine side ----

int64_t nowUs() {
    static const int64_t f = [] { LARGE_INTEGER x; QueryPerformanceFrequency(&x); return x.QuadPart; }();
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return t.QuadPart / f * 1000000 + t.QuadPart % f * 1000000 / f;
}
// All bridges a thread serves in one block share one allowance for waiting, so
// that late plug-ins cost their own sound and never the whole mix. A block
// begins when a plug-in is called that was already called since the last start.
struct Allowance { uint32_t block = 1; int64_t start = 0; };
thread_local Allowance tlsAllowance;
constexpr double kShare = 0.6;    // of the block, for all waiting together
constexpr double kAtLeast = 0.05; // for each, or one late plug-in would silence all after it

class Bridged final : public HostedPlugin {
    Handle map, work, doneEv, child, toChild, fromChild;
    Shared* sh = nullptr;
    std::thread reader;
    std::mutex writeM, callM, replyM;
    std::condition_variable replyCv;
    std::map<int, Msg> replies;
    int nextId = 1;
    std::atomic<bool> dead{false}, closing{false};
    std::atomic<int> pluginLatency{0};
    std::mutex snapM;
    json snap;  // what the plug-in last said about itself
    std::vector<ParamInfo> infos;
    bool offline = false, buffered = false, lost = false;
    std::atomic<int64_t> stuckSince{0};
    uint32_t lastDone = 0;
    uint32_t seenBlock = 0;  // audio thread
    std::atomic<uint32_t> misses{0};

    // What was played while the plug-in was too far behind to be given a block.
    LateEvents late;

    // Buffered mode: finished blocks wait here until their time.
    std::vector<float> delay[2];
    int64_t streamPos = 0;
    uint32_t pulled = 0;
    std::vector<int64_t> slotPos;

    void takeSnap(const json& j) {
        if (!j.contains("s")) return;
        std::lock_guard<std::mutex> l(snapM);
        snap = j["s"];
        pluginLatency = snap.value("latency", 0);
        d.tuningVerified = snap.value("verified", false);
        d.tuning = snap.value("route", "none");
        d.bendRange = snap.value("range", 2.0);
    }
    template <class T> T snapped(const char* k, T def) const { std::lock_guard<std::mutex> l(const_cast<std::mutex&>(snapM)); return snap.value(k, def); }

    void died(const char* why) {
        if (dead.exchange(true)) return;
        { std::lock_guard<std::mutex> l(replyM); }
        replyCv.notify_all();
        if (closing) return;
        logLine("%s: %s", d.name.c_str(), why);
        PluginEvent e;
        e.type = PluginEvent::Crashed;
        e.text = why;
        emit(std::move(e));
    }
    void read() {
        Msg m;
        while (recvMsg(fromChild, m)) {
            takeSnap(m.j);
            int id = m.j.value("id", 0);
            if (id) {
                { std::lock_guard<std::mutex> l(replyM); replies[id] = std::move(m); }
                replyCv.notify_all();
            } else if (m.j.contains("ev")) {
                PluginEvent e;
                e.type = PluginEvent::Type(m.j.value("ev", 0));
                e.index = m.j.value("i", 0u);
                e.value = m.j.value("v", 0.0);
                emit(std::move(e));
            }
            m = Msg();
        }
        died("the plug-in stopped working");
    }
    bool call(json q, Msg& r, int timeoutMs = 15000, const std::vector<uint8_t>& bin = {}) {
        if (dead) return false;
        std::lock_guard<std::mutex> l(callM);
        int id = nextId++;
        q["id"] = id;
        if (!sendMsg(toChild, writeM, q, bin)) return false;
        std::unique_lock<std::mutex> u(replyM);
        bool got = replyCv.wait_for(u, std::chrono::milliseconds(timeoutMs), [&] { return dead || replies.count(id); });
        if (replies.count(id)) { r = std::move(replies[id]); replies.erase(id); return r.j.value("ok", false); }
        u.unlock();
        if (!got) kill("the plug-in stopped answering");
        return false;
    }
    void kill(const char* why) {
        died(why);
        TerminateProcess(child, 1);
    }

public:
    bool open(const PluginDesc& want, int bits, std::string& err) {
        d = want;
        std::string exe = engineFor(bits);
        if (!statPath(exe).exists) { err = bits == 32 ? "the part that hosts 32-bit plug-ins is missing" : "the plug-in host is missing"; return false; }
        SECURITY_ATTRIBUTES sa{sizeof sa, nullptr, FALSE};
        map.h = CreateFileMappingW(INVALID_HANDLE_VALUE, &sa, PAGE_READWRITE, 0, sizeof(Shared), nullptr);
        work.h = CreateEventW(&sa, FALSE, FALSE, nullptr);
        doneEv.h = CreateEventW(&sa, FALSE, FALSE, nullptr);
        Handle childIn, childOut;
        if (!map || !work || !doneEv || !CreatePipe(&childIn.h, &toChild.h, &sa, 1 << 16) || !CreatePipe(&fromChild.h, &childOut.h, &sa, 1 << 16)) { err = "Windows is out of resources"; return false; }
        sh = static_cast<Shared*>(MapViewOfFile(map, FILE_MAP_ALL_ACCESS, 0, 0, 0));
        if (!sh) { err = "not enough memory"; return false; }
        sh->magic = kBridgeMagic;
        sh->size = sizeof(Shared);
        std::vector<HANDLE> hs{map, work, doneEv, childIn, childOut};
        std::wstring args = L"--bridge";
        for (auto h : hs) args += L" " + std::to_wstring(uint32_t(reinterpret_cast<uintptr_t>(h)));
        PROCESS_INFORMATION pi{};
        {
            std::lock_guard<std::mutex> l(gSpawn);
            if (!spawn(exe, args, hs, nullptr, nullptr, pi)) { err = "the plug-in host could not be started"; return false; }
        }
        child.h = pi.hProcess;
        childIn.close();
        childOut.close();
        reader = std::thread([this] { read(); });
        Msg r;
        // Sample libraries and copy protection make some very slow to start.
        if (!call({{"m", "create"}, {"desc", toJson(want)}}, r, 180000)) {
            err = r.j.is_object() ? r.j.value("e", "") : "";
            if (err.empty()) err = "the plug-in crashed while starting";
            closing = true;
            return false;
        }
        auto t = d;
        d = descFrom(r.j["desc"]);
        d.tuning = t.tuning;
        takeSnap(r.j);
        return true;
    }
    ~Bridged() override {
        closing = true;
        if (!dead && child.h) {
            json q = {{"m", "quit"}};
            sendMsg(toChild, writeM, q);
        }
        toChild.close();
        if (child.h && WaitForSingleObject(child, 5000) != WAIT_OBJECT_0) TerminateProcess(child, 1);
        if (reader.joinable()) reader.join();
        if (sh) UnmapViewOfFile(sh);
    }

    bool prepare(double sr, int frames, std::string& err) override {
        if (frames > int(kMaxBlock)) { err = "the block size is too large"; return false; }
        rate = sr;
        maxFrames = frames;
        buffered = gBuffered;
        for (auto& x : delay) x.assign(size_t(frames) * 4, 0.f);
        streamPos = 0;
        pulled = sh->posted.load();
        slotPos.assign(kSlots, 0);
        Msg r;
        if (!call({{"m", "prepare"}, {"rate", sr}, {"frames", frames}}, r, 60000)) { err = r.j.is_object() ? r.j.value("e", "") : "the plug-in stopped working"; return false; }
        late.clear();
        prepared = true;
        return true;
    }
    void release() override { prepared = false; Msg r; call({{"m", "release"}}, r); }

    void fill(const ProcessData& now, Slot& s) {
        const ProcessData p = late.join(now);
        s.frames = p.frames;
        s.reset = resetWanted.exchange(false) || lost;
        lost = false;
        s.inCh = std::min(4, p.inCh);
        for (int c = 0; c < s.inCh; ++c) memcpy(s.in[c], p.in[c], size_t(p.frames) * sizeof(float));
        s.notes = std::min(int(kMaxNotes), p.noteCount);
        s.params = std::min(int(kMaxParams), p.paramCount);
        s.ccs = std::min(int(kMaxCcs), p.ccCount);
        if (s.notes) memcpy(s.note, p.notes, size_t(s.notes) * sizeof(NoteEvent));
        if (s.params) memcpy(s.param, p.params, size_t(s.params) * sizeof(ParamEvent));
        if (s.ccs) memcpy(s.cc, p.ccs, size_t(s.ccs) * sizeof(CcEvent));
        s.hasTransport = p.transport != nullptr;
        if (p.transport) s.transport = *p.transport;
    }
    bool waitFor(uint32_t target, int ms) {
        for (int i = 0; i < 400; ++i) {
            if (sh->done.load(std::memory_order_acquire) == target) return true;
            YieldProcessor();
        }
        int64_t end = nowMs() + ms;
        HANDLE hs[2] = {doneEv, child};
        while (sh->done.load(std::memory_order_acquire) != target) {
            int64_t left = end - nowMs();
            if (left <= 0) return false;
            if (WaitForMultipleObjects(2, hs, FALSE, DWORD(left)) != WAIT_OBJECT_0) return sh->done.load() == target;
        }
        return true;
    }
    // The same to the microsecond: Windows waits in whole milliseconds, so the
    // rest is spent looking.
    bool waitUntil(uint32_t target, int64_t endUs) {
        HANDLE hs[2] = {doneEv, child};
        for (int i = 0;; ++i) {
            if (sh->done.load(std::memory_order_acquire) == target) return true;
            if (i < 400) { YieldProcessor(); continue; }
            int64_t left = endUs - nowUs();
            if (left <= 0) return false;
            // On one's own processor sleeping may be the only way for the other
            // side to run, so give up the rest of the turn at least.
            if (left < 1000) SwitchToThread();
            else if (WaitForMultipleObjects(2, hs, FALSE, DWORD(left / 1000)) == WAIT_OBJECT_0 + 1) return sh->done.load() == target;
        }
    }
    // Bounded: a bridge that is late costs one wait, then silence without any
    // waiting until it has caught up.
    void process(const ProcessData& p) noexcept override {
        lastProcess.store(nowMs(), std::memory_order_relaxed);
        if (dead || !prepared || p.frames > maxFrames) { silence(p); return; }
        uint32_t post = sh->posted.load(std::memory_order_relaxed);
        uint32_t behind = post - sh->done.load(std::memory_order_acquire);
        if (offline && behind) { if (waitFor(post, 20000)) behind = 0; }
        if (behind >= kSlots - 1) {
            if (!late.keep(p)) lost = true;  // hopeless: silence everything later
            silence(p);
            return;
        }
        fill(p, sh->slot[post % kSlots]);
        slotPos[post % kSlots] = streamPos;
        sh->posted.store(post + 1, std::memory_order_release);
        SetEvent(work);
        if (!buffered) {
            bool ok = behind == 0;
            if (ok && offline) ok = waitFor(post + 1, 20000);
            else if (ok) {
                auto& a = tlsAllowance;
                int64_t now = nowUs();
                double us = 1e6 * p.frames / rate;
                if (seenBlock == a.block || now - a.start > int64_t(us)) { ++a.block; a.start = now; }
                seenBlock = a.block;
                ok = waitUntil(post + 1, std::max(a.start + int64_t(us * kShare), now + int64_t(us * kAtLeast)));
            }
            if (!ok) misses.fetch_add(1, std::memory_order_relaxed);
            if (!ok) { silence(p); return; }
            auto& s = sh->slot[post % kSlots];
            for (int c = 0; c < p.outCh; ++c) if (c < 2) memcpy(p.out[c], s.out[c], size_t(p.frames) * sizeof(float)); else memset(p.out[c], 0, size_t(p.frames) * sizeof(float));
            return;
        }
        if (offline) waitFor(post + 1, 20000);
        size_t n = delay[0].size();
        for (uint32_t done = sh->done.load(std::memory_order_acquire); pulled != done; ++pulled) {
            auto& s = sh->slot[pulled % kSlots];
            int64_t at = slotPos[pulled % kSlots] + maxFrames;  // when it is due
            for (int c = 0; c < 2; ++c)
                for (int i = 0; i < s.frames; ++i) if (at + i >= streamPos && at + i < streamPos + int64_t(n)) delay[c][size_t(at + i) % n] = s.out[c][i];
        }
        for (int c = 0; c < p.outCh; ++c)
            for (int i = 0; i < p.frames; ++i) {
                float* x = c < 2 ? &delay[c][size_t(streamPos + i) % n] : nullptr;
                p.out[c][i] = x ? *x : 0;
                if (x) *x = 0;
            }
        streamPos += p.frames;
    }

    int latency() const override { return pluginLatency + (buffered ? maxFrames : 0); }
    double tailSeconds() const override { return snapped("tail", 2.0); }

    std::vector<ParamInfo> params() override {
        Msg r;
        if (!call({{"m", "params"}}, r, 60000)) return infos;
        infos.clear();
        for (auto& x : r.j["p"]) {
            ParamInfo i;
            i.index = uint32_t(infos.size());
            i.id = x[0];
            i.name = x[1];
            i.unit = x[2];
            i.group = x[3];
            i.def = x[4];
            i.steps = x[5];
            int f = x[6];
            i.automatable = f & 1;
            i.readOnly = f & 2;
            i.hidden = f & 4;
            i.bypass = f & 8;
            infos.push_back(std::move(i));
        }
        return infos;
    }
    double getParam(uint32_t i) override { Msg r; return call({{"m", "get"}, {"i", i}}, r) ? r.j.value("v", 0.0) : 0; }
    // While playing, nobody waits for a knob; otherwise the value must be in place
    // before the next block or the start of a render.
    void setParam(uint32_t i, double v) override {
        json q = {{"m", "set"}, {"i", i}, {"v", v}};
        Msg r;
        if (offline || !audioRunning()) call(std::move(q), r);
        else if (!dead) sendMsg(toChild, writeM, q);
    }
    std::string paramText(uint32_t i, double v) override { Msg r; return call({{"m", "text"}, {"i", i}, {"v", v}}, r) ? r.j.value("t", "") : ""; }
    bool textToParam(uint32_t i, const std::string& s, double& v) override {
        Msg r;
        if (!call({{"m", "parse"}, {"i", i}, {"t", s}}, r)) return false;
        v = r.j.value("v", 0.0);
        return true;
    }
    std::vector<std::string> presets() override { Msg r; return call({{"m", "presets"}}, r, 60000) ? r.j["p"].get<std::vector<std::string>>() : std::vector<std::string>(); }
    int currentPreset() override { Msg r; return call({{"m", "preset?"}}, r) ? r.j.value("v", -1) : -1; }
    bool loadPreset(int i) override { Msg r; return call({{"m", "preset"}, {"i", i}}, r, 120000); }
    bool saveState(std::vector<uint8_t>& out) override {
        Msg r;
        out.clear();
        if (!call({{"m", "save"}}, r, 60000)) return false;
        out = std::move(r.bin);
        return true;
    }
    bool loadState(const uint8_t* p, size_t n) override { Msg r; return call({{"m", "load"}}, r, 120000, std::vector<uint8_t>(p, p + n)); }
    bool hasEditor() override { Msg r; return call({{"m", "editor?"}}, r) && r.j.value("v", false); }
    bool openEditor(const std::string& title) override {
        AllowSetForegroundWindow(GetProcessId(child));
        Msg r;
        return call({{"m", "editor"}, {"title", title}}, r, 60000);
    }
    void closeEditor() override { Msg r; call({{"m", "close"}}, r); }
    bool alive() const override { return !dead; }
    std::string microtuning() const override { return snapped<std::string>("micro", "none"); }
    std::vector<std::string> tuningRoutes() override { Msg r; return call({{"m", "routes"}}, r) ? r.j["p"].get<std::vector<std::string>>() : std::vector<std::string>(); }
    std::string tuning() const override { return snapped<std::string>("route", "none"); }
    bool tuningVerified() const override { return snapped("verified", false); }
    bool setTuning(const std::string& t) override { Msg r; return call({{"m", "tuning"}, {"t", t}}, r); }
    double bendRange() const override { return snapped("range", 2.0); }
    void setBendRange(double v) override { Msg r; call({{"m", "range"}, {"v", v}}, r); }
    void setOffline(bool on) override { offline = on; Msg r; call({{"m", "offline"}, {"v", on}}, r, 60000); }

    void onIdle() override {
        if (dead) return;
        uint32_t done = sh->done.load(), post = sh->posted.load();
        if (done == post || done != lastDone) { lastDone = done; stuckSince = 0; return; }
        if (!stuckSince) stuckSince = nowMs();
        else if (nowMs() - stuckSince > (offline ? 30000 : 3000)) kill("the plug-in stopped answering");
    }
};

// ---- bridge side ----

class Server {
    Shared* sh;
    HANDLE work, doneEv, in, out, wake = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    std::mutex writeM, queueM;
    std::deque<Msg> queue;
    std::unique_ptr<IPlugin> plug;
    std::atomic<IPlugin*> live{nullptr};
    std::atomic<bool> busy{false};

    json snapshot() {
        return {{"latency", plug->latency()}, {"tail", plug->tailSeconds()}, {"micro", plug->microtuning()}, {"route", plug->tuning()}, {"verified", plug->tuningVerified()}, {"range", plug->bendRange()}};
    }
    void audio() {
        DWORD task = 0;
        HANDLE mm = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
        if (mm) AvSetMmThreadPriority(mm, AVRT_PRIORITY_CRITICAL);  // like the engine's own thread, which waits for us
        else SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        for (;;) {
            WaitForSingleObject(work, INFINITE);
            for (uint32_t k = sh->done.load(); k != sh->posted.load(std::memory_order_acquire); ++k) {
                Slot& s = sh->slot[k % kSlots];
                const float* ip[] = {s.in[0], s.in[1], s.in[2], s.in[3]};
                float* op[] = {s.out[0], s.out[1]};
                ProcessData d{s.frames, ip, op, s.inCh, 2, s.note, s.notes, s.param, s.params, s.cc, s.ccs, s.hasTransport ? &s.transport : nullptr};
                IPlugin* p = live.load(std::memory_order_acquire);
                if (p && s.reset) p->reset();
                if (p) p->process(d); else silence(d);
                sh->done.store(k + 1, std::memory_order_release);
                SetEvent(doneEv);
            }
        }
    }
    void reply(int id, bool ok, json j = json::object(), const std::vector<uint8_t>& bin = {}) {
        if (!id) return;
        j["id"] = id;
        j["ok"] = ok;
        sendMsg(out, writeM, j, bin);
    }
    void handle(Msg& m) {
        auto& j = m.j;
        std::string op = j.value("m", "");
        int id = j.value("id", 0);
        std::string err;
        if (op == "create") {
            plug = createPlugin(descFrom(j["desc"]), false, err);
            if (plug) live = plug.get();
            reply(id, plug != nullptr, plug ? json{{"desc", toJson(plug->desc())}, {"s", snapshot()}} : json{{"e", err}});
            return;
        }
        if (!plug) { reply(id, false); return; }
        uint32_t i = j.contains("i") ? uint32_t(j["i"].get<int64_t>()) : 0;
        if (op == "prepare") { bool ok = plug->prepare(j["rate"], j["frames"], err); reply(id, ok, {{"e", err}, {"s", snapshot()}}); }
        else if (op == "release") { plug->release(); reply(id, true); }
        else if (op == "params") {
            json a = json::array();
            for (auto& p : plug->params()) a.push_back({p.id, p.name, p.unit, p.group, p.def, p.steps, (p.automatable ? 1 : 0) | (p.readOnly ? 2 : 0) | (p.hidden ? 4 : 0) | (p.bypass ? 8 : 0)});
            reply(id, true, {{"p", a}});
        }
        else if (op == "get") reply(id, true, {{"v", plug->getParam(i)}});
        else if (op == "set") { plug->setParam(i, j["v"]); reply(id, true); }
        else if (op == "text") reply(id, true, {{"t", plug->paramText(i, j["v"])}});
        else if (op == "parse") { double v = 0; bool ok = plug->textToParam(i, j["t"], v); reply(id, ok, {{"v", v}}); }
        else if (op == "presets") reply(id, true, {{"p", plug->presets()}});
        else if (op == "preset?") reply(id, true, {{"v", plug->currentPreset()}});
        else if (op == "preset") { bool ok = plug->loadPreset(int(i)); reply(id, ok, {{"s", snapshot()}}); }
        else if (op == "save") { std::vector<uint8_t> b; bool ok = plug->saveState(b); reply(id, ok, json::object(), b); }
        else if (op == "load") { bool ok = plug->loadState(m.bin.data(), m.bin.size()); reply(id, ok, {{"s", snapshot()}}); }
        else if (op == "editor?") reply(id, true, {{"v", plug->hasEditor()}});
        else if (op == "editor") reply(id, plug->openEditor(j["title"]));
        else if (op == "close") { plug->closeEditor(); reply(id, true); }
        else if (op == "routes") reply(id, true, {{"p", plug->tuningRoutes()}});
        else if (op == "tuning") { bool ok = plug->setTuning(j["t"]); reply(id, ok, {{"s", snapshot()}}); }
        else if (op == "range") { plug->setBendRange(j["v"]); reply(id, true, {{"s", snapshot()}}); }
        else if (op == "offline") { plug->setOffline(j["v"]); reply(id, true, {{"s", snapshot()}}); }
        else reply(id, false);
    }

public:
    Server(Shared* s, HANDLE w, HANDLE d, HANDLE i, HANDLE o) : sh(s), work(w), doneEv(d), in(i), out(o) {}
    int run() {
        std::thread([this] { audio(); }).detach();
        std::thread([this] {
            Msg m;
            while (recvMsg(in, m)) {
                { std::lock_guard<std::mutex> l(queueM); queue.push_back(std::move(m)); }
                SetEvent(wake);
                m = Msg();
            }
            // The engine closed the pipe or died. Give an orderly end two
            // seconds, then leave whatever the plug-in is doing.
            { std::lock_guard<std::mutex> l(queueM); queue.push_back(Msg{{{"m", "quit"}}, {}}); }
            SetEvent(wake);
            Sleep(2000);
            TerminateProcess(GetCurrentProcess(), 0);
        }).detach();
        for (;;) {
            waitMain(10, wake);
            for (;;) {
                Msg m;
                { std::lock_guard<std::mutex> l(queueM); if (queue.empty()) break; m = std::move(queue.front()); queue.pop_front(); }
                if (m.j.value("m", "") == "quit") {
                    live = nullptr;
                    if (plug) plug->closeEditor();
                    TerminateProcess(GetCurrentProcess(), 0);
                }
                try { handle(m); } catch (const std::exception& e) { reply(m.j.value("id", 0), false, {{"e", e.what()}}); }
            }
            idle();
            PluginEvent e;
            while (plug && plug->pollEvent(e)) {
                json j = {{"ev", int(e.type)}, {"i", e.index}, {"v", e.value}};
                if (e.type != PluginEvent::ParamEdited) j["s"] = snapshot();
                sendMsg(out, writeM, j);
            }
        }
    }
};

}  // namespace

void setBridgeBuffered(bool on) { gBuffered = on; }

std::unique_ptr<IPlugin> createBridged(const PluginDesc& d, int bits, std::string& err) {
    auto p = std::make_unique<Bridged>();
    if (!p->open(d, bits, err)) return nullptr;
    return p;
}

int bridgeMain(int argc, char** argv) {
    if (argc < 7) return 2;
    HANDLE h[5];
    for (int i = 0; i < 5; ++i) h[i] = reinterpret_cast<HANDLE>(uintptr_t(strtoul(argv[2 + i], nullptr, 10)));
    auto* sh = static_cast<Shared*>(MapViewOfFile(h[0], FILE_MAP_ALL_ACCESS, 0, 0, 0));
    if (!sh || sh->magic != kBridgeMagic || sh->size != sizeof(Shared)) return 2;
    crashQuietly();
    timeBeginPeriod(1);
    init();
    static Server s(sh, h[1], h[2], h[3], h[4]);
    return s.run();
}

ProbeResult runProbe(const std::string& exe, const std::string& path, int timeoutMs, int extraMs) {
    ProbeResult r;
    // A desktop nobody sees: licence and error boxes of a plug-in being scanned
    // must not pop up in front of a screen reader user.
    static wchar_t name[] = L"MaqamusicScan";
    static HDESK desk = CreateDesktopW(name, nullptr, nullptr, 0, GENERIC_ALL, nullptr);
    Handle rd, wr;
    if (!CreatePipe(&rd.h, &wr.h, nullptr, 1 << 16)) return r;
    PROCESS_INFORMATION pi{};
    {
        std::lock_guard<std::mutex> l(gSpawn);
        if (!spawn(exe, L"--probe \"" + wide(path) + L"\"", {wr}, wr, desk ? name : nullptr, pi)) return r;
    }
    r.started = true;
    Handle proc(pi.hProcess);
    wr.close();
    std::string text;
    int64_t end = nowMs() + timeoutMs;
    for (;;) {
        DWORD avail = 0;
        bool open = PeekNamedPipe(rd, nullptr, 0, nullptr, &avail, nullptr);
        if (avail) {
            std::vector<char> b(avail);
            DWORD got = 0;
            ReadFile(rd, b.data(), avail, &got, nullptr);
            text.append(b.data(), got);
            for (size_t k; (k = text.find('\n')) != std::string::npos; text.erase(0, k + 1)) {
                std::string line = trimmed(text.substr(0, k));
                if (line.compare(0, 8, "MQPROBE ")) continue;
                r.lines.push_back(line.substr(8));
                end = nowMs() + extraMs;
            }
            continue;
        }
        if (!open) break;
        if (nowMs() > end) { r.timedOut = true; break; }
        Sleep(10);
    }
    if (WaitForSingleObject(proc, r.timedOut ? 0 : 1000) != WAIT_OBJECT_0) TerminateProcess(proc, 1);
    return r;
}

}  // namespace mq::host
