// What the three in-process formats share: the gate between main and audio
// thread, the event queue to the core, and audio buffers per plug-in bus.
#pragma once
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstring>
#include <deque>
#include <functional>
#include <mutex>
#include <thread>
#include <vector>
#if defined(__i386__) || defined(__x86_64__)
#include <xmmintrin.h>
#endif
#include "host/plugin.h"
#include "host/util.h"

namespace mq::host {

// Single producer, single consumer.
template <class T, uint32_t N>
class Spsc {
    static_assert((N & (N - 1)) == 0, "power of two");
    T buf[N];
    std::atomic<uint32_t> w{0}, r{0};
public:
    bool push(const T& x) {
        uint32_t i = w.load(std::memory_order_relaxed);
        if (i - r.load(std::memory_order_acquire) >= N) return false;
        buf[i & (N - 1)] = x;
        w.store(i + 1, std::memory_order_release);
        return true;
    }
    bool pop(T& x) {
        uint32_t i = r.load(std::memory_order_relaxed);
        if (i == w.load(std::memory_order_acquire)) return false;
        x = buf[i & (N - 1)];
        r.store(i + 1, std::memory_order_release);
        return true;
    }
    bool empty() const { return r.load(std::memory_order_acquire) == w.load(std::memory_order_acquire); }
};

// The audio thread never waits here: when the main thread holds the gate (to
// load a state, to restart the plug-in) the block is silent. The main thread
// waits for the running block to finish.
class Gate {
    std::atomic<int> state{0};
    int depth = 0;  // main thread only
public:
    bool enterAudio() { int e = 0; return state.compare_exchange_strong(e, 1, std::memory_order_acquire); }
    void leaveAudio() { state.store(0, std::memory_order_release); }
    void lock() {
        if (depth++) return;
        for (int spins = 0;; ++spins) {
            int e = 0;
            if (state.compare_exchange_weak(e, 2, std::memory_order_acquire)) return;
            if (spins < 50) std::this_thread::yield();
            else std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
    }
    void unlock() { if (--depth == 0) state.store(0, std::memory_order_release); }
};
struct GateLock { Gate& g; explicit GateLock(Gate& x) : g(x) { g.lock(); } ~GateLock() { g.unlock(); } GateLock(const GateLock&) = delete; };

// Plug-ins may leave rounding, exception and denormal flags changed; the engine
// and the next plug-in must not inherit that.
class FpGuard {
#if defined(__i386__) || defined(__x86_64__)
    unsigned mx = _mm_getcsr();
    unsigned short cw = 0;
public:
    FpGuard() { __asm__ __volatile__("fnstcw %0" : "=m"(cw)); _mm_setcsr(mx | 0x8040); }
    ~FpGuard() { __asm__ __volatile__("fnclex\n\tfldcw %0" : : "m"(cw)); _mm_setcsr(mx & ~0x3Fu); }
#endif
};

// Non-interleaved scratch for a list of buses. Plug-ins always see our own
// buffers, so they may scribble on inputs and never see a null channel.
class BusBuffers {
    std::vector<float> data;
public:
    std::vector<int> chans;
    std::vector<float*> ptrs;               // flat, null at the end
    std::vector<float**> bus;               // per bus, into ptrs
    void setup(const std::vector<int>& channels, int maxFrames) {
        chans = channels;
        int total = 0;
        for (int c : chans) total += c;
        size_t stride = (size_t(maxFrames) + 15) & ~size_t(15);
        data.assign(stride * size_t(total) + 16, 0.f);
        auto base = reinterpret_cast<uintptr_t>(data.data());
        float* p = data.data() + ((64 - base % 64) % 64) / sizeof(float);
        ptrs.clear();
        for (int i = 0; i < total; ++i) ptrs.push_back(p + stride * size_t(i));
        ptrs.push_back(nullptr);
        bus.clear();
        size_t at = 0;
        for (int c : chans) { bus.push_back(ptrs.data() + at); at += size_t(c); }
    }
    int total() const { return int(ptrs.size()) - 1; }
    void clear(int n) { for (int i = 0; i < total(); ++i) memset(ptrs[size_t(i)], 0, size_t(n) * sizeof(float)); }
    // Bus 0 from host channels 1 and 2, bus 1 (side chain) from 3 and 4.
    void load(const ProcessData& d) {
        size_t n = size_t(d.frames) * sizeof(float);
        for (size_t b = 0; b < chans.size(); ++b) {
            int first = b == 0 ? 0 : 2, have = b < 2 ? std::max(0, std::min(2, d.inCh - first)) : 0;
            for (int c = 0; c < chans[b]; ++c) {
                float* dst = bus[b][c];
                if (c >= have) memset(dst, 0, n);
                else if (chans[b] == 1 && have == 2) for (int i = 0; i < d.frames; ++i) dst[i] = 0.5f * (d.in[first][i] + d.in[first + 1][i]);
                else memcpy(dst, d.in[first + c], n);
            }
        }
    }
    void store(const ProcessData& d) {
        size_t n = size_t(d.frames) * sizeof(float);
        for (int c = 0; c < d.outCh; ++c) {
            if (chans.empty() || chans[0] == 0) memset(d.out[c], 0, n);
            else if (chans[0] == 1) memcpy(d.out[c], bus[0][0], n);
            else if (c < 2) memcpy(d.out[c], bus[0][c], n);
            else memset(d.out[c], 0, n);
        }
    }
};

// Events of blocks the plug-in could not be given. Dropping them would leave
// notes hanging, or a held note silent for good.
class LateEvents {
    static constexpr int kMost = 512;
    std::vector<NoteEvent> n = std::vector<NoteEvent>(kMost);
    std::vector<ParamEvent> p = std::vector<ParamEvent>(kMost);
    std::vector<CcEvent> c = std::vector<CcEvent>(kMost);
    int nn = 0, np = 0, nc = 0;
    template <class T> static bool add(std::vector<T>& v, int& have, const T* e, int count, bool now) {
        for (int i = 0; i < count; ++i) {
            if (have >= kMost) return false;
            v[size_t(have)] = e[i];
            if (!now) v[size_t(have)].frame = 0;
            ++have;
        }
        return true;
    }
public:
    void clear() { nn = np = nc = 0; }
    bool keep(const ProcessData& d) {  // false: no more room
        bool a = add(n, nn, d.notes, d.noteCount, false), b = add(p, np, d.params, d.paramCount, false);
        return add(c, nc, d.ccs, d.ccCount, false) && a && b;
    }
    // The block with the late events in front. Valid until the next call.
    ProcessData join(const ProcessData& d) {
        if (!nn && !np && !nc) return d;
        add(n, nn, d.notes, d.noteCount, true);
        add(p, np, d.params, d.paramCount, true);
        add(c, nc, d.ccs, d.ccCount, true);
        ProcessData x = d;
        x.notes = n.data(); x.noteCount = nn;
        x.params = p.data(); x.paramCount = np;
        x.ccs = c.data(); x.ccCount = nc;
        clear();
        return x;
    }
};

inline void silence(const ProcessData& d) { for (int c = 0; c < d.outCh; ++c) memset(d.out[c], 0, size_t(d.frames) * sizeof(float)); }

void markMainThread();
bool isMainThread();
// True on a thread while it is inside a plug-in's process call.
inline thread_local bool tlsAudio = false;
struct AudioScope { bool was = tlsAudio; AudioScope() { tlsAudio = true; } ~AudioScope() { tlsAudio = was; } };

class HostedPlugin;
// Every living instance, for idle(). Bridged ones may be made on any thread.
void addHosted(HostedPlugin*);
void removeHosted(HostedPlugin*);

class HostedPlugin : public IPlugin {
protected:
    PluginDesc d;
    Gate gate;
    std::atomic<int64_t> lastProcess{0};
    std::atomic<bool> resetWanted{false};
    std::atomic<bool> prepared{false};
    std::mutex evm;
    std::deque<PluginEvent> events;
    double rate = 48000;
    int maxFrames = 512;
    static constexpr int kQuiet = 256;
    std::vector<float> quiet = std::vector<float>(size_t(kQuiet) * 3, 0.f);
    std::atomic<bool> played{false};  // something was sent since the last reset

    std::atomic<bool> rendering{false};  // off-line: waiting beats a gap
    LateEvents late;

    // One block of the plug-in itself, on the audio thread, with the gate held.
    virtual void run(const ProcessData&) noexcept {}
    // A short block without notes that nobody hears.
    void runQuiet() noexcept {
        int n = std::min(kQuiet, maxFrames);
        float* z = quiet.data();
        const float* in[] = {z, z};
        float* out[] = {z + kQuiet, z + 2 * kQuiet};
        TransportInfo t{rate, 120, 0, 0, 0, 0, 0, 4, 4, false, false, false};
        memset(z, 0, size_t(kQuiet) * sizeof(float));
        run({n, in, out, 2, 2, nullptr, 0, nullptr, 0, nullptr, 0, &t});
    }

    void emit(PluginEvent e) {
        std::lock_guard<std::mutex> l(evm);
        // Only the last value of a dragged knob matters, and one notice of each other kind.
        for (auto& o : events) if (o.type == e.type && (e.type != PluginEvent::ParamEdited || o.index == e.index)) { o = std::move(e); return; }
        events.push_back(std::move(e));
    }
    void emit(PluginEvent::Type t) { PluginEvent e; e.type = t; emit(std::move(e)); }
    bool audioRunning() const { return prepared && nowMs() - lastProcess.load(std::memory_order_relaxed) < 250; }
public:
    HostedPlugin() { addHosted(this); }
    ~HostedPlugin() override { removeHosted(this); }
    const PluginDesc& desc() const override { return d; }
    bool pollEvent(PluginEvent& e) override {
        std::lock_guard<std::mutex> l(evm);
        if (events.empty()) return false;
        e = std::move(events.front());
        events.pop_front();
        return true;
    }
    void process(const ProcessData& now) noexcept override {
        lastProcess.store(nowMs(), std::memory_order_relaxed);
        if (!prepared || now.frames > maxFrames) { silence(now); return; }
        while (!gate.enterAudio()) {
            if (!rendering) {
                if (!late.keep(now)) resetWanted = true;
                silence(now);
                return;
            }
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        if (prepared) {
            const ProcessData p = late.join(now);
            // "All sound off" takes effect a moment later in some plug-ins, so a note
            // in the same block would die with the old ones. Give it a block of its own.
            if (p.noteCount && resetWanted && played) runQuiet();
            run(p);
            if (p.noteCount || p.ccCount) played = true;
        } else silence(now);
        gate.leaveAudio();
    }
    void reset() override { resetWanted = true; }
    bool alive() const override { return true; }
    virtual void onIdle() {}
    bool tuningVerified() const override { return d.tuningVerified; }
    // What the scan measured; a hand-made choice (setTuning) counts as unverified.
    void applyTuning(const PluginDesc& want) {
        bool ok = !want.tuning.empty() && setTuning(want.tuning);  // may set a range of its own
        if (want.bendRange > 0) setBendRange(want.bendRange);
        if (ok) d.tuningVerified = want.tuningVerified;
        d.tuning = tuning();
        d.bendRange = bendRange();
    }
};

std::unique_ptr<IPlugin> createVst2(const PluginDesc&, std::string& err);
std::unique_ptr<IPlugin> createVst3(const PluginDesc&, std::string& err);
std::unique_ptr<IPlugin> createClap(const PluginDesc&, std::string& err);
std::unique_ptr<IPlugin> createBridged(const PluginDesc&, int bits, std::string& err);
// Adds the "copies" route to a plug-in that can only play one pitch offset at a
// time. create makes one more of the same.
using Creator = std::function<std::unique_ptr<IPlugin>(const PluginDesc&, std::string& err)>;
std::unique_ptr<IPlugin> withCopies(const PluginDesc&, Creator create, std::string& err);
bool probeVst2(const std::string& path, std::vector<PluginDesc>&, std::string& err);
bool probeVst3(const std::string& path, std::vector<PluginDesc>&, std::string& err);
bool probeClap(const std::string& path, std::vector<PluginDesc>&, std::string& err);

inline const char* const kHostName = "Maqamusic";
inline const char* const kHostVendor = "Riad Assoum";
inline const char* const kHostVersion = "4.0";

}  // namespace mq::host
