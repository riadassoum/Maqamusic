#include "device.h"
#include <cstring>
#define MINIAUDIO_IMPLEMENTATION
#define MA_NO_DECODING
#define MA_NO_ENCODING
#define MA_NO_GENERATION
#define MA_NO_RESOURCE_MANAGER
#define MA_NO_NODE_GRAPH
#define MA_NO_ENGINE
#define MA_NO_JACK
#include "miniaudio.h"
#include "core/graph.h"
#include "latency.h"
#include "wasapi.h"

namespace mq {

struct Device::Impl {
    Device* owner = nullptr;
    ma_context ctx{};
    bool ctxOk = false;
    ma_backend backend = ma_backend_null;
    ma_device dev{};
    bool devOk = false;
    Callback cb;
    std::vector<float> buf[2], inBuf[16];
    float* inPtr[16];
    int inCh = 0, rate = 48000, slack = 0;
    int64_t lastNs = 0;
    std::atomic<int64_t> worst{0};
    // For list(): kept, because Windows does not get back everything a context
    // took when it is made and dropped each time.
    std::vector<std::pair<ma_backend, std::unique_ptr<ma_context>>> listers;
#ifdef _WIN32
    WasapiOut fast;
    bool useFast = false;
#endif

    static void data(ma_device* d, void* out, const void* in, ma_uint32 frames) {
        auto* p = (Impl*)d->pUserData;
        const float* i = (const float*)in;
        float* o = (float*)out;
        // A callback that starts later than the hardware can bridge was heard as a gap.
        int64_t t = nowNs();
        if (p->lastNs && t - p->lastNs > p->worst.load(std::memory_order_relaxed)) p->worst.store(t - p->lastNs, std::memory_order_relaxed);
        if (p->lastNs && (double)(t - p->lastNs) * 1e-9 * p->rate > (double)frames + p->slack) p->owner->xruns_.fetch_add(1, std::memory_order_relaxed);
        p->lastNs = t;
        while (frames > 0) {
            int n = (int)std::min<ma_uint32>(frames, 4096);
            bool rec = i && p->inCh;
            if (rec) {
                for (int c = 0; c < p->inCh; ++c) for (int k = 0; k < n; ++k) p->inBuf[c][(size_t)k] = i[k * p->inCh + c];
                i += n * p->inCh;
            }
            p->cb(rec ? p->inPtr : nullptr, rec ? p->inCh : 0, p->buf[0].data(), p->buf[1].data(), n);
            for (int k = 0; k < n; ++k) { o[2 * k] = clamp(p->buf[0][(size_t)k], -1.0f, 1.0f); o[2 * k + 1] = clamp(p->buf[1][(size_t)k], -1.0f, 1.0f); }
            o += 2 * n;
            frames -= (ma_uint32)n;
        }
    }
    static void note(const ma_device_notification* n) {
        auto* p = (Impl*)n->pDevice->pUserData;
        if (n->type == ma_device_notification_type_stopped && !p->owner->closing_.load()) p->owner->lost_.store(true);
        if (n->type == ma_device_notification_type_rerouted) p->owner->rerouted_.store(true);
    }
    bool openContext(const std::string& type, std::string& err) {
        ma_backend b = ma_backend_null;
        bool any = type.empty();
        if (any) {
#ifdef _WIN32
            b = ma_backend_wasapi;
#endif
        } else {
            const std::pair<const char*, ma_backend> names[] = {{"wasapi", ma_backend_wasapi}, {"dsound", ma_backend_dsound}, {"winmm", ma_backend_winmm},
                {"alsa", ma_backend_alsa}, {"pulseaudio", ma_backend_pulseaudio}, {"null", ma_backend_null}};
            bool found = false;
            for (auto& n : names) if (type == n.first) { b = n.second; found = true; }
            if (!found) { err = "There is no audio system called " + type + "."; return false; }
        }
        if (ctxOk && backend == b && !any) return true;
        if (ctxOk) { ma_context_uninit(&ctx); ctxOk = false; }
        ma_context_config cc = ma_context_config_init();
        cc.threadPriority = ma_thread_priority_realtime;
        ma_result r = MA_ERROR;
        if (!(any && b == ma_backend_null)) r = ma_context_init(&b, 1, &cc, &ctx);
        if (r != MA_SUCCESS && any) r = ma_context_init(nullptr, 0, &cc, &ctx);
        if (r != MA_SUCCESS) { err = std::string("The audio system could not be started: ") + ma_result_description(r); return false; }
        ctxOk = true;
        backend = ctx.backend;
        return true;
    }
};

static const char* typeName(ma_backend b) {
    switch (b) {
    case ma_backend_wasapi: return "wasapi";
    case ma_backend_dsound: return "dsound";
    case ma_backend_winmm: return "winmm";
    case ma_backend_alsa: return "alsa";
    case ma_backend_pulseaudio: return "pulseaudio";
    case ma_backend_null: return "null";
    default: return ma_get_backend_name(b);
    }
}
static std::string idText(ma_backend b, const ma_device_id& id) {
#ifdef _WIN32
    if (b == ma_backend_wasapi) {
        char o[512] = {0};
        WideCharToMultiByte(CP_UTF8, 0, (const wchar_t*)id.wasapi, -1, o, sizeof o - 1, nullptr, nullptr);
        return o;
    }
#endif
    std::string s;
    const unsigned char* p = (const unsigned char*)&id;
    size_t n = sizeof id;
    while (n > 1 && p[n - 1] == 0) --n;
    static const char* hex = "0123456789abcdef";
    for (size_t i = 0; i < n; ++i) { s += hex[p[i] >> 4]; s += hex[p[i] & 15]; }
    return s;
}

Device::Device() : p_(std::make_unique<Impl>()) { p_->owner = this; }
Device::~Device() {
    close();
    if (p_->ctxOk) ma_context_uninit(&p_->ctx);
    for (auto& x : p_->listers) ma_context_uninit(x.second.get());
}

std::vector<DeviceType> Device::list() {
    std::vector<DeviceType> out;
    const std::vector<ma_backend> all = {
#ifdef _WIN32
        ma_backend_wasapi, ma_backend_dsound, ma_backend_winmm,
#else
        ma_backend_pulseaudio, ma_backend_alsa,
#endif
        ma_backend_null};
    for (ma_backend b : all) {
        ma_context* c = nullptr;
        for (auto& x : p_->listers) if (x.first == b) c = x.second.get();
        if (!c) {
            auto made = std::make_unique<ma_context>();
            if (ma_context_init(&b, 1, nullptr, made.get()) != MA_SUCCESS) continue;
            c = made.get();
            p_->listers.emplace_back(b, std::move(made));
        }
        ma_device_info *po = nullptr, *pi = nullptr;
        ma_uint32 no = 0, ni = 0;
        if (ma_context_get_devices(c, &po, &no, &pi, &ni) == MA_SUCCESS) {
            DeviceType t;
            t.type = typeName(b);
            for (ma_uint32 i = 0; i < no; ++i) t.outputs.push_back({idText(b, po[i].id), po[i].name, po[i].isDefault != 0});
            for (ma_uint32 i = 0; i < ni; ++i) t.inputs.push_back({idText(b, pi[i].id), pi[i].name, pi[i].isDefault != 0});
            if (!t.outputs.empty()) out.push_back(std::move(t));
        }
    }
    return out;
}

bool Device::open(const DeviceRequest& rq, Callback cb, std::string& err) {
    close();
    rq_ = rq;
    Impl& p = *p_;
    p.cb = std::move(cb);
#ifdef _WIN32
    // Playback in shared mode goes our own way. Should that fail for any reason,
    // miniaudio still gets its try: two chances of a sound are better than one.
    if ((rq.type.empty() || rq.type == "wasapi") && !rq.wantInput && !rq.exclusive && rq.rate == 0) {
        WasapiRequest w;
        bool found = true;
        if (!rq.output.empty() && rq.output != "default") {
            w.output = rq.output;
            if (rq.output.compare(0, 2, "{0") != 0) {           // a name, not an id
                found = false;
                for (auto& t : list()) if (t.type == "wasapi") for (auto& e : t.outputs) if (!found && e.name == rq.output) { w.output = e.id; found = true; }
            }
        }
        w.period = rq.block;
        w.queueMs = rq.queueMs < 0 ? 5 : rq.queueMs;
        w.raw = rq.raw;
        w.classic = rq.classic;
        w.adaptive = rq.adaptive;
        std::string why;
        if (found && p.fast.open(w, [this](float* l, float* r, int n) { p_->cb(nullptr, 0, l, r, n); }, why)) {
            p.useFast = true;
            describe();
            lost_ = false;
            return true;
        }
        if (found && !why.empty()) fprintf(stderr, "low-latency output: %s\n", why.c_str());
    }
#endif
    if (!p.openContext(rq.type, err)) return false;
    ma_device_id outId{}, inId{};
    bool haveOut = false, haveIn = false;
    auto wanted = [](const std::string& s) { return !s.empty() && s != "default"; };
    if (wanted(rq.output) || wanted(rq.input)) {
        ma_device_info *po = nullptr, *pi = nullptr;
        ma_uint32 no = 0, ni = 0;
        if (ma_context_get_devices(&p.ctx, &po, &no, &pi, &ni) != MA_SUCCESS) { err = "The audio devices could not be listed."; return false; }
        auto pick = [&](const std::string& s, ma_device_info* d, ma_uint32 n, ma_device_id& id) {
            for (ma_uint32 i = 0; i < n; ++i) if (idText(p.backend, d[i].id) == s) { id = d[i].id; return true; }
            for (ma_uint32 i = 0; i < n; ++i) if (s == d[i].name) { id = d[i].id; return true; }
            return false;
        };
        if (wanted(rq.output) && !(haveOut = pick(rq.output, po, no, outId))) { err = "The output device is not connected: " + rq.output; return false; }
        if (wanted(rq.input) && !(haveIn = pick(rq.input, pi, ni, inId))) { err = "The input device is not connected: " + rq.input; return false; }
    }
    ma_result r = MA_ERROR;
    auto attempt = [&](int block) {
        ma_device_config c = ma_device_config_init(rq.wantInput ? ma_device_type_duplex : ma_device_type_playback);
        c.playback.format = ma_format_f32;
        c.playback.channels = 2;
        c.playback.pDeviceID = haveOut ? &outId : nullptr;
        c.playback.shareMode = rq.exclusive ? ma_share_mode_exclusive : ma_share_mode_shared;
        c.capture.format = ma_format_f32;
        c.capture.channels = 0;
        c.capture.pDeviceID = haveIn ? &inId : nullptr;
        c.capture.shareMode = ma_share_mode_shared;
        c.sampleRate = (ma_uint32)rq.rate;  // 0 = the device's own, which the low-latency path needs
        c.periodSizeInFrames = (ma_uint32)block;
        c.periods = p.backend == ma_backend_wasapi || p.backend == ma_backend_null ? 2 : 3;
        c.performanceProfile = ma_performance_profile_low_latency;
        c.noFixedSizedCallback = MA_TRUE;
        c.noPreSilencedOutputBuffer = MA_TRUE;
        c.noClip = MA_TRUE;
        c.wasapi.noAutoConvertSRC = MA_TRUE;
        c.wasapi.usage = ma_wasapi_usage_pro_audio;
        c.dataCallback = Impl::data;
        c.notificationCallback = Impl::note;
        c.pUserData = &p;
        closing_ = false;
        memset(&p.dev, 0, sizeof p.dev);
        r = ma_device_init(&p.ctx, &c, &p.dev);
        p.devOk = r == MA_SUCCESS;
#ifdef _WIN32
        // miniaudio 0.11.26 forgets this one event when the system refuses the
        // device; every other way out clears the structure.
        if (!p.devOk && p.dev.stopEvent) ma_event_uninit(&p.dev.stopEvent);
#endif
        return p.devOk;
    };
    auto fast = [&] { return p.dev.playback.internalPeriodSizeInFrames < p.dev.playback.internalSampleRate * 95 / 10000; };
    std::vector<int> tries;
    if (rq.block > 0) tries = {rq.block};
    else if (p.backend == ma_backend_wasapi && !rq.exclusive) tries = {128, 160, 192, 240, 256, 480};
    else tries = {p.backend == ma_backend_null ? 480 : 0};
    // miniaudio rounds the period down to the driver's step and silently takes
    // the classic 10 ms path when that is less than asked for, so each size is
    // tried and what really came out decides.
    for (size_t i = 0; i < tries.size(); ++i) {
        if (!attempt(tries[i])) {
            if (r == MA_NO_DEVICE) break;          // no other size will find one
            continue;
        }
        if (i + 1 == tries.size() || fast()) break;
        closing_ = true;
        ma_device_uninit(&p.dev);
        p.devOk = false;
    }
    if (!p.devOk) {
        err = std::string("The audio device could not be opened: ") + ma_result_description(r) + ".";
        if (rq.exclusive) err += " Another program may be using it, or it does not allow exclusive use.";
        return false;
    }
    ma_device& d = p.dev;
    info_ = DeviceInfo{};
    info_.open = true;
    info_.type = typeName(p.backend);
    char nm[MA_MAX_DEVICE_NAME_LENGTH + 1] = {0};
    if (ma_device_get_name(&d, ma_device_type_playback, nm, sizeof nm, nullptr) == MA_SUCCESS) info_.name = nm;
    if (rq.wantInput && ma_device_get_name(&d, ma_device_type_capture, nm, sizeof nm, nullptr) == MA_SUCCESS) info_.inputName = nm;
    info_.rate = (int)d.sampleRate;
    double k = (double)d.sampleRate / d.playback.internalSampleRate;
    info_.block = (int)(d.playback.internalPeriodSizeInFrames * k + 0.5);
    info_.exclusive = p.backend != ma_backend_null && d.playback.shareMode == ma_share_mode_exclusive;
    info_.path = p.backend == ma_backend_null ? "null" : info_.exclusive ? "exclusive" : (p.backend == ma_backend_wasapi && fast() ? "low-latency" : "standard");
    info_.outLatency = info_.block * (int)(info_.path == "low-latency" ? 2 : std::max<ma_uint32>(1, d.playback.internalPeriods));
    info_.inputChannels = rq.wantInput ? (int)d.capture.channels : 0;
    if (rq.wantInput) info_.inLatency = (int)((double)d.capture.internalPeriodSizeInFrames * 2 * d.sampleRate / d.capture.internalSampleRate + 0.5);
    p.inCh = info_.inputChannels;
    if (p.inCh > 16) { err = "The input device has more than 16 channels."; close(); return false; }
    p.rate = info_.rate;
    p.slack = info_.outLatency * 3 / 2 + info_.rate / 500;
    p.lastNs = 0;
    for (auto& b : p.buf) b.assign(4096, 0.0f);
    for (int c = 0; c < p.inCh; ++c) { p.inBuf[c].assign(4096, 0.0f); p.inPtr[c] = p.inBuf[c].data(); }
    lost_ = false;
    xruns_ = 0;
    return true;
}
bool Device::start(std::string& err) {
#ifdef _WIN32
    if (p_->useFast) {
        if (p_->fast.start(err)) return true;
        close();
        return false;
    }
#endif
    ma_result r = ma_device_start(&p_->dev);
    if (r == MA_SUCCESS) return true;
    err = std::string("The audio device did not start: ") + ma_result_description(r) + ".";
    close();
    return false;
}
void Device::close() {
    closing_ = true;
#ifdef _WIN32
    if (p_->useFast) { p_->fast.close(); p_->useFast = false; }
#endif
    if (p_->devOk) { ma_device_uninit(&p_->dev); p_->devOk = false; }
    info_ = DeviceInfo{};
    lost_ = false;
}

void Device::describe() {
#ifdef _WIN32
    const WasapiInfo& w = p_->fast.info();
    info_ = DeviceInfo{};
    info_.open = true;
    info_.type = "wasapi";
    info_.name = w.name;
    info_.id = w.id;
    info_.path = w.path;
    info_.rate = w.rate;
    info_.block = w.period;
    info_.minBlock = w.minPeriod;
    info_.maxBlock = w.maxPeriod;
    info_.buffer = w.buffer;
    info_.outLatency = p_->fast.queue();
    info_.afterMs = w.streamLatencyMs;
    info_.raw = w.raw;
    info_.adaptive = rq_.adaptive;
    info_.proAudio = p_->fast.proAudio();
#endif
}
bool Device::lost() const {
#ifdef _WIN32
    if (p_->useFast) return p_->fast.lost();
#endif
    return lost_.load();
}
uint64_t Device::xruns() const {
#ifdef _WIN32
    if (p_->useFast) return p_->fast.glitches();
#endif
    return xruns_.load();
}
double Device::measuredMs() const {
#ifdef _WIN32
    if (p_->useFast) return p_->fast.measuredMs();
#endif
    return 0;
}
double Device::worstWakeMs() {
#ifdef _WIN32
    if (p_->useFast) return p_->fast.worstWakeMs();
#endif
    return (double)p_->worst.exchange(0) * 1e-6;
}
Device::Poll Device::poll(bool& moved) {
    moved = false;
#ifdef _WIN32
    if (p_->useFast && !p_->fast.lost()) {
        if (p_->fast.moved()) { moved = true; return Poll::Reopen; }
        info_.proAudio = p_->fast.proAudio();
        if (p_->fast.grew()) {
            int q = p_->fast.queue();
            rq_.queueMs = 1000.0 * q / info_.rate;
            if (q <= info_.buffer) { describe(); return Poll::Tuned; }
            // The card's buffer is full: only a longer period gives more room.
            rq_.block = std::min(std::max(info_.maxBlock, info_.block), info_.block * 2);
            if (rq_.block == info_.block) rq_.classic = true;
            return Poll::Reopen;
        }
    }
#endif
    return Poll::Nothing;
}

}  // namespace mq
