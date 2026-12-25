#include "test.h"
#include <chrono>
#include <complex>
#include <cstdlib>
#include <cstring>
#include <new>

std::vector<TestCase>& allTests() { static std::vector<TestCase> v; return v; }
static int gFails = 0;
void failTest(const char* file, int line, const std::string& what) {
    const char* s = strrchr(file, '/');
    printf("  FAILED %s:%d  %s\n", s ? s + 1 : file, line, what.c_str());
    fflush(stdout);
    ++gFails;
}
std::atomic<long> gAudioAllocs{0};

// Every allocation of the program passes here; those on an audio thread count.
#if !defined(__SANITIZE_ADDRESS__) && !defined(__SANITIZE_THREAD__)
void* operator new(size_t n) {
    if (mq::tInAudio) gAudioAllocs.fetch_add(1);
    if (void* p = malloc(n ? n : 1)) return p;
    throw std::bad_alloc();
}
void operator delete(void* p) noexcept { if (p && mq::tInAudio) gAudioAllocs.fetch_add(1); free(p); }
void operator delete(void* p, size_t) noexcept { if (p && mq::tInAudio) gAudioAllocs.fetch_add(1); free(p); }
#endif

namespace mqt {

// format "test": uid "impulse" gives one sample of 1 (times velocity) per
// note-on, "gate" a constant while notes are held, "delay:N" is an effect
// with N samples of latency, "record" logs events.
struct TestPlugin : IPlugin {
    PluginDesc d;
    int lat = 0;
    std::vector<float> dl[2];
    size_t w = 0;
    int held = 0;
    std::atomic<double> p0{0.5};
    explicit TestPlugin(const PluginDesc& x) : d(x) {
        d.name = d.uid;
        d.instrument = d.uid == "impulse" || d.uid == "gate";
        d.effect = !d.instrument;
        if (d.uid.compare(0, 6, "delay:") == 0) lat = atoi(d.uid.c_str() + 6);
    }
    const PluginDesc& desc() const override { return d; }
    bool prepare(double, int, std::string&) override { for (auto& b : dl) b.assign((size_t)lat + 1, 0); w = 0; held = 0; return true; }
    void release() override {}
    void process(const ProcessData& q) noexcept override {
        int ni = 0, pi = 0;
        for (int i = 0; i < q.frames; ++i) {
            float hit = 0;
            for (; ni < q.noteCount && q.notes[ni].frame <= i; ++ni) {
                if (q.notes[ni].type == NoteEvent::On) { ++held; hit += q.notes[ni].velocity; }
                if (q.notes[ni].type == NoteEvent::Off || q.notes[ni].type == NoteEvent::Choke) --held;
            }
            for (; pi < q.paramCount && q.params[pi].frame <= i; ++pi) p0 = q.params[pi].value;
            for (int c = 0; c < 2; ++c) {
                if (d.uid == "impulse") q.out[c][i] = hit;
                else if (d.uid == "gate") q.out[c][i] = (float)held;
                else if (d.uid == "param") q.out[c][i] = q.in[c][i] * (float)p0.load();
                else if (d.uid == "nan") q.out[c][i] = NAN;
                else if (d.uid == "side") q.out[c][i] = q.inCh == 4 ? q.in[2 + c][i] : 0;
                else { dl[c][w] = q.in[c][i]; q.out[c][i] = dl[c][(w + 1) % dl[c].size()]; }
            }
            w = (w + 1) % dl[0].size();
        }
    }
    void reset() override { for (auto& b : dl) std::fill(b.begin(), b.end(), 0.0f); held = 0; }
    int latency() const override { return lat; }
    double tailSeconds() const override { return 0; }
    std::vector<ParamInfo> params() override { ParamInfo i; i.index = 7; i.id = "a:b"; i.name = "Level"; i.def = 0.5; return {i}; }
    double getParam(uint32_t) override { return p0; }
    void setParam(uint32_t, double v) override { p0 = v; }
    std::string paramText(uint32_t, double v) override { return std::to_string(v); }
    bool textToParam(uint32_t, const std::string& s, double& v) override { v = atof(s.c_str()); return true; }
    std::vector<std::string> presets() override { return {}; }
    int currentPreset() override { return -1; }
    bool loadPreset(int) override { return false; }
    bool saveState(std::vector<uint8_t>& o) override { o = {1, 2, 3}; return true; }
    bool loadState(const uint8_t*, size_t) override { return true; }
    bool hasEditor() override { return false; }
    bool openEditor(const std::string&) override { return false; }
    void closeEditor() override {}
    bool alive() const override { return true; }
    std::string microtuning() const override { return "per-note"; }
};

Rig::Rig(int rate, int workers) : e([this](const json& j) { std::lock_guard<std::mutex> g(m); events.push_back(j); }, workers), sr(rate) { e.useVirtualDevice(rate); }
std::string Rig::code(const std::string& method, json p) {
    try { e.call(method, p); } catch (const ApiError& x) { return x.code; }
    return "";
}
Stereo Rig::run(int64_t n, std::vector<int> blocks) {
    e.idle();
    Stereo s;
    s.l.resize((size_t)n); s.r.resize((size_t)n);
    size_t k = 0;
    for (int64_t at = 0; at < n;) {
        int b = (int)std::min<int64_t>(blocks[k++ % blocks.size()], n - at);
        e.processor().process(nullptr, 0, &s.l[(size_t)at], &s.r[(size_t)at], b);
        at += b;
    }
    e.idle();
    return s;
}
json Rig::waitEvent(const std::string& name, double seconds) {
    auto end = std::chrono::steady_clock::now() + std::chrono::duration<double>(seconds);
    for (;;) {
        e.idle();
        {
            std::lock_guard<std::mutex> g(m);
            for (size_t i = 0; i < events.size(); ++i) if (events[i]["ev"] == name) { json j = events[i]; events.erase(events.begin() + (long)i); return j; }
        }
        if (std::chrono::steady_clock::now() > end) { failTest(__FILE__, __LINE__, "no event " + name); return json::object(); }
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}
json Rig::render(json p) {
    call("render.start", p);
    for (;;) {
        e.idle();
        {
            std::lock_guard<std::mutex> g(m);
            for (size_t i = 0; i < events.size(); ++i)
                if (events[i]["ev"] == "render.done" || events[i]["ev"] == "render.failed") {
                    json j = events[i];
                    events.erase(events.begin() + (long)i);
                    if (j["ev"] == "render.failed") failTest(__FILE__, __LINE__, "render failed: " + j.value("e", ""));
                    return j;
                }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(2));
    }
}
json note(double p, double len, double key, double cents, double vel) { return {{"p", p}, {"len", len}, {"key", key}, {"cents", cents}, {"vel", vel}}; }
json midiTrack(const std::string& id, json notes, double len) {
    return {{"id", id}, {"name", id}, {"output", "master"}, {"clips", json::array({{{"id", "c"}, {"kind", "midi"}, {"pos", 0}, {"len", len}, {"notes", notes}}})}};
}
std::string tempFile(const std::string& name) { return tempDirUtf8() + "mqtest-" + name; }
void writeWav(const std::string& path, const std::vector<float>& x, int rate) {
    std::string err;
    auto w = AudioWriter::create(path, FileFormat::Wav32f, rate, 1, false, err);
    if (!w || !w->write(x.data(), (int64_t)x.size()) || !w->close()) failTest(__FILE__, __LINE__, "cannot write " + path);
}
double rms(const std::vector<float>& x, size_t a, size_t b) { double s = 0; for (size_t i = a; i < b; ++i) s += (double)x[i] * x[i]; return std::sqrt(s / (double)(b - a)); }
double maxDiff(const std::vector<float>& a, const std::vector<float>& b, size_t from) {
    double m = 0;
    for (size_t i = from; i < std::min(a.size(), b.size()); ++i) m = std::max(m, (double)std::fabs(a[i] - b[i]));
    return m;
}
double measureHz(const std::vector<float>& x, size_t a, size_t b, double rate, double hz) {
    auto mag = [&](double f) {
        double re = 0, im = 0, n = (double)(b - a), w = 2 * kPi * f / rate;
        std::complex<double> z(1, 0), dz = std::polar(1.0, w);
        for (size_t i = a; i < b; ++i) {
            double t = (double)(i - a) / n, h = 0.42 - 0.5 * std::cos(2 * kPi * t) + 0.08 * std::cos(4 * kPi * t);
            re += h * x[i] * z.real(); im += h * x[i] * z.imag();
            z *= dz;
        }
        return re * re + im * im;
    };
    double lo = hz * std::exp2(-60 / 1200.0), hi = hz * std::exp2(60 / 1200.0), best = hz, bm = -1;
    int n = 60;
    for (int i = 0; i <= n; ++i) { double f = lo + (hi - lo) * i / n, m = mag(f); if (m > bm) { bm = m; best = f; } }
    double d = (hi - lo) / n;
    for (int k = 0; k < 14; ++k) {
        d *= 0.5;
        double p = mag(best - d), q = mag(best + d);
        if (p > bm) { bm = p; best -= d; } else if (q > bm) { bm = q; best += d; }
    }
    return best;
}
}  // namespace mqt

int main(int argc, char** argv) {
    mq::gTestPlugin = [](const mq::PluginDesc& d) -> std::unique_ptr<mq::IPlugin> { return std::make_unique<mqt::TestPlugin>(d); };
    int run = 0, bad = 0;
    for (auto& t : allTests()) {
        if (argc > 1 && !strstr(t.name, argv[1])) continue;
        int before = gFails;
        auto t0 = std::chrono::steady_clock::now();
        try {
            t.fn();
        } catch (const mq::ApiError& e) {
            failTest(t.name, 0, "error " + e.code + ": " + e.text);
        } catch (const std::exception& e) {
            failTest(t.name, 0, e.what());
        }
        double s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
        printf("%s %s (%.2f s)\n", gFails == before ? "ok    " : "FAILED", t.name, s);
        fflush(stdout);
        ++run;
        bad += gFails != before;
    }
    printf("%d tests, %d failed\n", run, bad);
    return bad ? 1 : 0;
}
