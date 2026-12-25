#ifdef _WIN32
#include <initguid.h>
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <avrt.h>
#include <mmreg.h>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>
#include "wasapi.h"
#include "latency.h"
#include "core/util.h"

namespace mq {
namespace {
// Written out here: which of these a MinGW import library carries varies.
const GUID kEnumClass = {0xBCDE0395, 0xE52F, 0x467C, {0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E}};
const GUID kEnumIid = {0xA95664D2, 0x9614, 0x4F35, {0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6}};
const GUID kClient = {0x1CB9AD4C, 0xDBFA, 0x4C32, {0xB1, 0x78, 0xC2, 0xF5, 0x68, 0xA7, 0x03, 0xB2}};
const GUID kClient2 = {0x726778CD, 0xF60A, 0x4EDA, {0x82, 0xDE, 0xE4, 0x76, 0x10, 0xCD, 0x78, 0xAA}};
const GUID kClient3 = {0x7ED4EE07, 0x8E67, 0x4CD4, {0x8C, 0x1A, 0x2B, 0x7A, 0x59, 0x87, 0xAD, 0x42}};
const GUID kRender = {0xF294ACFC, 0x3146, 0x4483, {0xA7, 0xBF, 0xAD, 0xDC, 0xA7, 0xC2, 0x60, 0xE2}};
const GUID kClock = {0xCD63314F, 0x3FBA, 0x4A1B, {0x81, 0x2C, 0xEF, 0x96, 0x35, 0x87, 0x28, 0xE7}};
const GUID kNotify = {0x7991EEC9, 0x7E89, 0x4D85, {0x83, 0x90, 0x6C, 0x70, 0x3C, 0xEC, 0x60, 0xC0}};
const GUID kFloatSub = {0x00000003, 0x0000, 0x0010, {0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71}};
const PROPERTYKEY kName = {{0xA45C254E, 0xDF1C, 0x4EFD, {0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0}}, 14};
const PROPERTYKEY kRawOk = {{0x8943B373, 0x388C, 0x4395, {0xB5, 0x57, 0xBC, 0x6D, 0xBA, 0xFF, 0xAF, 0xDB}}, 2};

template <class T> void drop(T*& p) { if (p) { p->Release(); p = nullptr; } }
std::string utf8(const wchar_t* w) {
    if (!w) return "";
    int n = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    std::string s((size_t)std::max(0, n - 1), '\0');
    if (n > 1) WideCharToMultiByte(CP_UTF8, 0, w, -1, &s[0], n, nullptr, nullptr);
    return s;
}
std::wstring wide(const std::string& s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, nullptr, 0);
    std::wstring w((size_t)std::max(1, n), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, &w[0], n);
    w.resize(wcslen(w.c_str()));
    return w;
}
double qpc() {
    static const double f = [] { LARGE_INTEGER q; QueryPerformanceFrequency(&q); return 1.0 / (double)q.QuadPart; }();
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return (double)c.QuadPart * f;
}
std::string failed(const char* what, HRESULT hr) {
    char b[160];
    const char* why = hr == AUDCLNT_E_DEVICE_IN_USE ? "another program uses it exclusively"
                    : hr == AUDCLNT_E_DEVICE_INVALIDATED ? "it was disconnected"
                    : hr == AUDCLNT_E_SERVICE_NOT_RUNNING ? "the Windows audio service is not running"
                    : hr == HRESULT_FROM_WIN32(ERROR_NOT_FOUND) ? "there is no sound device" : nullptr;
    if (why) snprintf(b, sizeof b, "%s: %s.", what, why);
    else snprintf(b, sizeof b, "%s (error 0x%08lx).", what, (unsigned long)hr);
    return b;
}
// The render thread and whoever opens the device each need COM once.
struct Com {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    ~Com() { if (SUCCEEDED(hr)) CoUninitialize(); }
};

class Watcher : public IMMNotificationClient {
public:
    std::atomic<bool> moved{false};
    ULONG STDMETHODCALLTYPE AddRef() override { return (ULONG)InterlockedIncrement(&n_); }
    ULONG STDMETHODCALLTYPE Release() override {
        LONG n = InterlockedDecrement(&n_);
        if (!n) delete this;
        return (ULONG)n;
    }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** o) override {
        if (id == kNotify || id == IID_IUnknown) { *o = static_cast<IMMNotificationClient*>(this); AddRef(); return S_OK; }
        *o = nullptr;
        return E_NOINTERFACE;
    }
    HRESULT STDMETHODCALLTYPE OnDeviceStateChanged(LPCWSTR, DWORD) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnDeviceAdded(LPCWSTR) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnDeviceRemoved(LPCWSTR) override { return S_OK; }
    HRESULT STDMETHODCALLTYPE OnDefaultDeviceChanged(EDataFlow flow, ERole role, LPCWSTR) override {
        if (flow == eRender && role == eConsole) moved.store(true);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE OnPropertyValueChanged(LPCWSTR, const PROPERTYKEY) override { return S_OK; }
    virtual ~Watcher() = default;
private:
    LONG n_ = 1;
};
}  // namespace

struct WasapiOut::Impl {
    WasapiOut* owner;
    WasapiRequest rq;
    Pull pull;
    IMMDeviceEnumerator* en = nullptr;
    IMMDevice* dev = nullptr;
    IAudioClient* cl = nullptr;
    IAudioRenderClient* out = nullptr;
    IAudioClock* clock = nullptr;
    Watcher* watch = nullptr;
    HANDLE event = nullptr;
    std::thread th;
    std::atomic<bool> quit{false};
    std::vector<float> l, r;
    WAVEFORMATEX* fmt = nullptr;
    enum { F32, I16, I24, I32 } kind = F32;

    HRESULT activate() {
        drop(cl);
        HRESULT hr = dev->Activate(kClient3, CLSCTX_ALL, nullptr, (void**)&cl);
        if (FAILED(hr)) { cl = nullptr; hr = dev->Activate(kClient, CLSCTX_ALL, nullptr, (void**)&cl); }
        if (FAILED(hr)) cl = nullptr;
        return hr;
    }
    // Must come before the format is asked for and before Initialize.
    bool properties(bool raw) {
        IAudioClient2* c2 = nullptr;
        if (FAILED(cl->QueryInterface(kClient2, (void**)&c2)) || !c2) return false;
        AudioClientProperties p{};
        p.cbSize = sizeof p;
        p.eCategory = AudioCategory_Media;
        p.Options = raw ? AUDCLNT_STREAMOPTIONS_RAW : AUDCLNT_STREAMOPTIONS_NONE;
        HRESULT hr = c2->SetClientProperties(&p);
        c2->Release();
        return SUCCEEDED(hr) && raw;
    }
    bool rawOffered() {
        IPropertyStore* ps = nullptr;
        if (FAILED(dev->OpenPropertyStore(STGM_READ, &ps)) || !ps) return false;
        PROPVARIANT v;
        PropVariantInit(&v);
        bool ok = SUCCEEDED(ps->GetValue(kRawOk, &v)) && v.vt == VT_BOOL && v.boolVal != VARIANT_FALSE;
        PropVariantClear(&v);
        ps->Release();
        return ok;
    }
    bool format() {
        if (fmt) { CoTaskMemFree(fmt); fmt = nullptr; }
        if (FAILED(cl->GetMixFormat(&fmt)) || !fmt) { fmt = nullptr; return false; }
        bool flt = fmt->wFormatTag == WAVE_FORMAT_IEEE_FLOAT;
        if (fmt->wFormatTag == WAVE_FORMAT_EXTENSIBLE && fmt->cbSize >= 22) flt = ((WAVEFORMATEXTENSIBLE*)fmt)->SubFormat == kFloatSub;
        int bits = fmt->wBitsPerSample;
        if (flt && bits == 32) kind = F32;
        else if (!flt && bits == 16) kind = I16;
        else if (!flt && bits == 24) kind = I24;
        else if (!flt && bits == 32) kind = I32;
        else return false;
        return fmt->nChannels >= 1;
    }
    // Puts n frames at the start of what the card is given next.
    HRESULT write(int n, bool silent) {
        BYTE* b = nullptr;
        HRESULT hr = out->GetBuffer((UINT32)n, &b);
        if (FAILED(hr)) return hr;
        if (silent) return out->ReleaseBuffer((UINT32)n, AUDCLNT_BUFFERFLAGS_SILENT);
        const int ch = fmt->nChannels;
        for (int done = 0; done < n;) {
            int m = std::min(n - done, (int)l.size());
            pull(l.data(), r.data(), m);
            for (int i = 0; i < m; ++i, b += fmt->nBlockAlign) {
                float s[2] = {clamp(l[(size_t)i], -1.0f, 1.0f), clamp(r[(size_t)i], -1.0f, 1.0f)};
                if (ch == 1) s[0] = 0.5f * (s[0] + s[1]);
                for (int c = 0; c < ch; ++c) {
                    float x = c < 2 ? s[c] : 0.0f;
                    if (kind == F32) ((float*)b)[c] = x;
                    else if (kind == I16) ((int16_t*)b)[c] = (int16_t)lrintf(x * 32767);
                    else if (kind == I32) ((int32_t*)b)[c] = (int32_t)(x * 2147483000.0);
                    else { int32_t v = (int32_t)(x * 8388607); b[c * 3] = (BYTE)v; b[c * 3 + 1] = (BYTE)(v >> 8); b[c * 3 + 2] = (BYTE)(v >> 16); }
                }
            }
            done += m;
        }
        return out->ReleaseBuffer((UINT32)n, 0);
    }

    void run() {
        Com com;
        DWORD task = 0;
        HANDLE mm = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
        if (mm) AvSetMmThreadPriority(mm, AVRT_PRIORITY_CRITICAL);
        else SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
        owner->pro_.store(mm != nullptr);
        const int rate = (int)fmt->nSamplesPerSec, period = owner->info_.period, room = owner->info_.buffer;
        GlitchMeter meter;
        QueueTuner tuner;
        tuner.start(rate, period, owner->queue_.load(), rq.adaptive);
        meter.start(rate, period);
        // The silence start() queued counts as written.
        int64_t written = start0;
        UINT64 freq = 0;
        if (clock && FAILED(clock->GetFrequency(&freq))) freq = 0;
        double last = qpc(), nextClock = last + 0.3;
        int misses = 0;
        while (!quit.load(std::memory_order_acquire)) {
            DWORD w = WaitForSingleObject(event, 200);
            if (quit.load(std::memory_order_acquire)) break;
            double now = qpc(), gap = (now - last) * 1000;
            last = now;
            if (gap > owner->worst_.load(std::memory_order_relaxed)) owner->worst_.store(gap, std::memory_order_relaxed);
            UINT32 pad = 0;
            HRESULT hr = cl->GetCurrentPadding(&pad);
            if (FAILED(hr)) { owner->lost_.store(true); break; }
            // A driver whose event never comes: after two seconds it counts as gone.
            if (w == WAIT_TIMEOUT) { if (++misses >= 10) { owner->lost_.store(true); break; } } else misses = 0;
            now = qpc();
            if (int g = meter.add(now, written - (int64_t)pad, (int64_t)pad)) {
                owner->glitches_.fetch_add((uint64_t)g);
                if (tuner.glitch(now)) { owner->queue_.store(tuner.queue()); owner->grew_.store(true); }
            }
            int n = std::min(owner->queue_.load(std::memory_order_relaxed), room) - (int)pad;
            n = std::min(n, room - (int)pad);
            if (n > 0) {
                hr = write(n, false);
                if (FAILED(hr)) { owner->lost_.store(true); break; }
                written += n;
            }
            if (freq && now >= nextClock) {
                UINT64 pos = 0, at = 0;
                if (clock->GetPosition(&pos, &at) == S_OK) {
                    double t = qpc();
                    double ms = 1000 * ((double)written / rate - (double)pos / (double)freq - (t - (double)at * 1e-7));
                    if (ms > 0 && ms < 2000) {
                        double m = owner->measured_.load(std::memory_order_relaxed);
                        owner->measured_.store(m == 0 ? ms : m + (ms - m) * 0.2, std::memory_order_relaxed);
                    }
                }
                nextClock = now + 0.1;
            }
        }
        if (mm) AvRevertMmThreadCharacteristics(mm);
    }
    int64_t start0 = 0;

    void free() {
        if (th.joinable()) {
            quit.store(true, std::memory_order_release);
            SetEvent(event);
            th.join();
        }
        if (cl) cl->Stop();
        drop(out);
        drop(clock);
        drop(cl);
        if (en && watch) en->UnregisterEndpointNotificationCallback(watch);
        drop(watch);
        drop(dev);
        drop(en);
        if (fmt) { CoTaskMemFree(fmt); fmt = nullptr; }
        if (event) { CloseHandle(event); event = nullptr; }
    }
};

WasapiOut::WasapiOut() : p_(std::make_unique<Impl>()) { p_->owner = this; }
WasapiOut::~WasapiOut() { close(); }
void WasapiOut::close() { p_->free(); }
bool WasapiOut::moved() { return p_->watch && p_->rq.output.empty() && p_->watch->moved.exchange(false); }

bool WasapiOut::open(const WasapiRequest& rq, Pull pull, std::string& err) {
    close();
    static thread_local Com com;       // whatever this thread already had stays as it is
    Impl& p = *p_;
    p.rq = rq;
    p.pull = std::move(pull);
    info_ = WasapiInfo{};
    lost_ = false; grew_ = false; glitches_ = 0; measured_ = 0; worst_ = 0;
    auto fail = [&](const char* what, HRESULT hr) { err = failed(what, hr); p.free(); return false; };
    HRESULT hr = CoCreateInstance(kEnumClass, nullptr, CLSCTX_ALL, kEnumIid, (void**)&p.en);
    if (FAILED(hr)) { p.en = nullptr; return fail("Windows audio could not be reached", hr); }
    hr = rq.output.empty() ? p.en->GetDefaultAudioEndpoint(eRender, eConsole, &p.dev) : p.en->GetDevice(wide(rq.output).c_str(), &p.dev);
    if (FAILED(hr)) { p.dev = nullptr; return fail("The sound device could not be found", hr); }
    if (rq.output.empty()) {
        p.watch = new Watcher;
        if (FAILED(p.en->RegisterEndpointNotificationCallback(p.watch))) drop(p.watch);
    }
    LPWSTR id = nullptr;
    if (SUCCEEDED(p.dev->GetId(&id)) && id) { info_.id = utf8(id); CoTaskMemFree(id); }
    IPropertyStore* ps = nullptr;
    if (SUCCEEDED(p.dev->OpenPropertyStore(STGM_READ, &ps)) && ps) {
        PROPVARIANT v;
        PropVariantInit(&v);
        if (SUCCEEDED(ps->GetValue(kName, &v)) && v.vt == VT_LPWSTR) info_.name = utf8(v.pwszVal);
        PropVariantClear(&v);
        ps->Release();
    }
    hr = p.activate();
    if (FAILED(hr)) return fail("The sound device could not be opened", hr);
    const bool raw = rq.raw && p.rawOffered();
    info_.raw = p.properties(raw);
    if (!p.format()) return fail("The sound device uses a format that is not supported", E_FAIL);

    // The low-latency way: only in the device's own format, and only periods
    // that are a whole number of the driver's steps.
    bool done = false;
    IAudioClient3* c3 = nullptr;
    if (!rq.classic && SUCCEEDED(p.cl->QueryInterface(kClient3, (void**)&c3)) && c3) {
        UINT32 def = 0, step = 0, lo = 0, hi = 0;
        hr = c3->GetSharedModeEnginePeriod(p.fmt, &def, &step, &lo, &hi);
        if (SUCCEEDED(hr) && lo > 0) {
            step = std::max<UINT32>(1, step);
            UINT32 want = rq.period > 0 ? (UINT32)rq.period : lo;
            want = std::min(hi, std::max(lo, (want + step - 1) / step * step));
            hr = c3->InitializeSharedAudioStream(AUDCLNT_STREAMFLAGS_EVENTCALLBACK, want, p.fmt, nullptr);
            if (hr == AUDCLNT_E_ENGINE_PERIODICITY_LOCKED) {
                // Another program fixed the period for everybody; take that one.
                WAVEFORMATEX* cur = nullptr;
                UINT32 now = 0;
                if (SUCCEEDED(c3->GetCurrentSharedModeEnginePeriod(&cur, &now)) && now) {
                    CoTaskMemFree(cur);
                    want = now;
                    hr = c3->InitializeSharedAudioStream(AUDCLNT_STREAMFLAGS_EVENTCALLBACK, want, p.fmt, nullptr);
                }
            }
            if (SUCCEEDED(hr)) {
                done = true;
                info_.period = (int)want;
            }
            info_.minPeriod = (int)lo; info_.maxPeriod = (int)hi; info_.defaultPeriod = (int)def;
        }
        c3->Release();
    }
    if (!done) {
        // A client whose Initialize failed may not be used again.
        hr = p.activate();
        if (FAILED(hr)) return fail("The sound device could not be opened", hr);
        info_.raw = p.properties(raw);
        if (!p.format()) return fail("The sound device uses a format that is not supported", E_FAIL);
        REFERENCE_TIME def = 100000, lo = 0;
        p.cl->GetDevicePeriod(&def, &lo);
        REFERENCE_TIME room = std::max<REFERENCE_TIME>(4 * def, (REFERENCE_TIME)(rq.queueMs * 10000) + 2 * def);
        hr = p.cl->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, room, 0, p.fmt, nullptr);
        if (FAILED(hr)) return fail("The sound device could not be opened", hr);
        info_.period = (int)((double)def * p.fmt->nSamplesPerSec / 1e7 + 0.5);
        if (!info_.defaultPeriod) info_.minPeriod = info_.maxPeriod = info_.defaultPeriod = info_.period;
    }
    info_.rate = (int)p.fmt->nSamplesPerSec;
    info_.channels = p.fmt->nChannels;
    info_.path = done && info_.period < info_.rate * 95 / 10000 ? "low-latency" : "standard";
    UINT32 room = 0;
    if (FAILED(hr = p.cl->GetBufferSize(&room))) return fail("The sound device could not be opened", hr);
    info_.buffer = (int)room;
    REFERENCE_TIME lat = 0;
    if (SUCCEEDED(p.cl->GetStreamLatency(&lat))) info_.streamLatencyMs = (double)lat / 1e4;
    queue_ = std::min(QueueTuner::beginWith(info_.rate, info_.period, rq.queueMs), info_.buffer);
    p.event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (FAILED(hr = p.cl->SetEventHandle(p.event))) return fail("The sound device could not be opened", hr);
    if (FAILED(hr = p.cl->GetService(kRender, (void**)&p.out))) { p.out = nullptr; return fail("The sound device could not be opened", hr); }
    if (FAILED(p.cl->GetService(kClock, (void**)&p.clock))) p.clock = nullptr;
    p.l.assign(4096, 0.0f);
    p.r.assign(4096, 0.0f);
    return true;
}

bool WasapiOut::start(std::string& err) {
    Impl& p = *p_;
    // The card starts on silence, so the first callback is not in a hurry.
    p.start0 = queue_.load();
    HRESULT hr = p.write((int)p.start0, true);
    if (SUCCEEDED(hr)) hr = p.cl->Start();
    if (FAILED(hr)) { err = failed("The sound device did not start", hr); close(); return false; }
    p.quit = false;
    p.th = std::thread([this] { p_->run(); });
    return true;
}

}  // namespace mq
#endif
