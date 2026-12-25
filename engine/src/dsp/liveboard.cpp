#include "liveboard.h"
#include <atomic>
#include <cstring>
#include <map>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>
#include "core/graph.h"
#include "core/util.h"
#include "io/audiofile.h"
#include "liverack.h"
#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#endif

namespace mq {
namespace {
using json = nlohmann::json;
constexpr double kSr = 44100, kTau = 2 * kPi;
constexpr int kChunk = 256, kMaxVoices = 240;

double num(const json& j, const char* k, double d) { auto i = j.find(k); return i != j.end() && i->is_number() ? i->get<double>() : d; }
int whole(const json& j, const char* k, int d) { return (int)clamp(num(j, k, d), -2e9, 2e9); }
double arg(const json& a, size_t i, double d = 0) { return a.is_array() && i < a.size() && a[i].is_number() ? a[i].get<double>() : d; }
const json kNone = json::array();
const json& list(const json& p, const char* k) { auto i = p.find(k); return i != p.end() && i->is_array() ? *i : kNone; }

// ---- FluidSynth, when the add-on has it ---------------------------------------

struct Fluid {
    void* (*newSettings)(); void (*delSettings)(void*);
    int (*setnum)(void*, const char*, double); int (*setint)(void*, const char*, int);
    void* (*newSynth)(void*); void (*delSynth)(void*);
    int (*sfload)(void*, const char*, int); void* (*getSfont)(void*, int);
    void (*iterStart)(void*); void* (*iterNext)(void*); int (*bankOf)(void*); int (*numOf)(void*);
    int (*noteon)(void*, int, int, int); int (*noteoff)(void*, int, int); int (*cc)(void*, int, int, int);
    int (*program)(void*, int, int, int, int); int (*setGen)(void*, int, int, float); void (*gain)(void*, float);
    int (*soundsOff)(void*, int); int (*notesOff)(void*, int); int (*bend)(void*, int, int); int (*sens)(void*, int, int);
    int (*reset)(void*); int (*write)(void*, int, void*, int, int, void*, int, int);
    bool load(const std::string& path, std::string& err) {
#ifdef _WIN32
        int n = MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
        std::wstring w((size_t)std::max(1, n), L'\0');
        MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, &w[0], n);
        for (auto& c : w) if (c == L'/') c = L'\\';
        HMODULE h = LoadLibraryExW(w.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS);
        if (!h) { err = "FluidSynth could not be loaded (error " + std::to_string(GetLastError()) + ")."; return false; }
        auto get = [&](const char* s) { return (void*)GetProcAddress(h, s); };
#else
        void* h = dlopen(path.c_str(), RTLD_NOW);
        if (!h) { err = "FluidSynth could not be loaded."; return false; }
        auto get = [&](const char* s) { return dlsym(h, s); };
#endif
        bool ok = true;
        auto bindTo = [&](auto& f, const char* s) { void* p = get(s); if (!p) { ok = false; err = std::string("This FluidSynth has no ") + s + "."; } memcpy(&f, &p, sizeof p); };
        bindTo(newSettings, "new_fluid_settings"); bindTo(delSettings, "delete_fluid_settings");
        bindTo(setnum, "fluid_settings_setnum"); bindTo(setint, "fluid_settings_setint");
        bindTo(newSynth, "new_fluid_synth"); bindTo(delSynth, "delete_fluid_synth"); bindTo(sfload, "fluid_synth_sfload");
        bindTo(getSfont, "fluid_synth_get_sfont_by_id"); bindTo(iterStart, "fluid_sfont_iteration_start"); bindTo(iterNext, "fluid_sfont_iteration_next");
        bindTo(bankOf, "fluid_preset_get_banknum"); bindTo(numOf, "fluid_preset_get_num");
        bindTo(noteon, "fluid_synth_noteon"); bindTo(noteoff, "fluid_synth_noteoff"); bindTo(cc, "fluid_synth_cc");
        bindTo(program, "fluid_synth_program_select"); bindTo(setGen, "fluid_synth_set_gen"); bindTo(gain, "fluid_synth_set_gain");
        bindTo(soundsOff, "fluid_synth_all_sounds_off"); bindTo(notesOff, "fluid_synth_all_notes_off");
        bindTo(bend, "fluid_synth_pitch_bend"); bindTo(sens, "fluid_synth_pitch_wheel_sens"); bindTo(reset, "fluid_synth_system_reset");
        bindTo(write, "fluid_synth_write_float");
        // Its Windows build prints warnings to stdout, which is our line to the
        // add-on. Nobody would read them, so it says nothing.
        void* (*setLog)(int, void*, void*) = nullptr;
        void* q = get("fluid_set_log_function");
        memcpy(&setLog, &q, sizeof q);
        if (setLog) for (int level = 0; level < 5; ++level) setLog(level, nullptr, nullptr);
        return ok;
    }
};

// ---- voices -------------------------------------------------------------------

struct Bank { std::vector<int16_t> data; };

struct LiveVoice {
    uint64_t id = 0;
    bool perc = false, stolen = false, noBend = false, finished = false;
    int drumKey = -1, choke = -1;
    int64_t delay = 0;
    virtual ~LiveVoice() = default;
    virtual void render(double* l, double* r, int n) = 0;
    virtual void release() = 0;
    virtual void cut() = 0;             // out of the way within milliseconds
    virtual void bend(double semitones) = 0;
    virtual double loudness() const = 0;
    virtual bool held() const { return false; }
    virtual bool fading() const { return false; }
};

constexpr int kTable = 2048;
using Table = std::vector<double>;
// One cycle of the summed partials, with the fixed phases of mixer.py.
std::shared_ptr<const Table> wavetable(const std::vector<double>& partials) {
    static std::mutex m;
    static std::map<std::vector<double>, std::shared_ptr<const Table>> cache;
    std::lock_guard<std::mutex> g(m);
    std::vector<double> key;
    for (double p : partials) key.push_back(std::nearbyint(p * 1000));
    if (cache.size() > 500) cache.clear();
    auto& e = cache[key];
    if (e) return e;
    double sum = 0;
    for (double p : partials) if (p > 0) sum += p;
    if (sum == 0) sum = 1;
    const double norm = 1 / std::max(1.0, sum * 0.5);
    std::vector<double> ph;
    uint64_t seed = 0x2545F4914F6CDD1DULL;       // only its low 31 bits ever matter
    for (size_t k = 0; k < partials.size(); ++k) { seed = (1103515245ull * seed + 12345) & 0x7fffffff; ph.push_back((double)seed / 0x7fffffff * kTau); }
    auto t = std::make_shared<Table>((size_t)kTable);
    for (int i = 0; i < kTable; ++i) {
        double x = kTau * i / kTable, s = 0;
        for (size_t k = 0; k < partials.size(); ++k) if (partials[k] > 0) s += partials[k] * std::sin(x * (double)(k + 1) + ph[k]);
        (*t)[(size_t)i] = s * norm;
    }
    return e = t;
}

// mixer.py, class Voice
struct ToneVoice : LiveVoice {
    std::shared_ptr<const Table> bright, dark;
    double step, step0, step2 = 0, step20 = 0, pos = 0, pos2 = 0, amp, noise, swell, detune, vibInc, vibDepth, vibPhase = 0, breathPhase = 0;
    double env = 1, envMult, brightMult, cur = 1, relFrom = 0, panL, panR;
    bool loop, breath, releasing = false, centred;
    int64_t t = 0, length;
    int atk, relPos = 0, relLen = (int)(0.04 * kSr);
    uint32_t seed = 12345;
    // a: freq decay sustain noise amp loop attack breath bright detune swell vibrato vibDepth pan
    ToneVoice(const json& a, const std::vector<double>& partials) {
        bright = wavetable(partials);
        std::vector<double> d;
        for (size_t k = 0; k < partials.size(); ++k) d.push_back(partials[k] * std::pow(0.4, (double)k));
        dark = wavetable(d);
        const double freq = clamp(arg(a, 0, 440), 1.0, 20000.0), decay = arg(a, 1, 1), attack = arg(a, 6, 0.006), pan = clamp(arg(a, 13), -1.0, 1.0);
        const bool sustain = arg(a, 2) != 0;
        noise = arg(a, 3); amp = arg(a, 4, 0.22); loop = arg(a, 5) != 0; breath = arg(a, 7) != 0;
        detune = arg(a, 9); swell = arg(a, 10); vibInc = arg(a, 11) * kTau / kSr; vibDepth = arg(a, 12);
        step = freq * kTable / kSr;
        if (detune != 0) { double half = std::exp2(detune / 2400); step /= half; step20 = step2 = freq * half * kTable / kSr; }
        step0 = step;
        const double slow = std::max(0.05 * kSr, std::max(1.0, std::floor(decay * kSr)));
        const double ring = sustain ? std::max(2.2, decay * 2) : decay;
        length = loop ? 1 << 30 : std::max<int64_t>(1, (int64_t)(ring * kSr));
        atk = std::max(1, (int)(attack * kSr));
        envMult = std::exp(-(sustain ? 2.2 : 4.0) / slow);
        brightMult = std::exp(-arg(a, 8, 2.5) / slow);
        const double ang = (pan + 1) * kPi / 4;
        centred = pan == 0;
        panL = centred ? 1 : std::min(1.0, std::sqrt(2.0) * std::cos(ang));
        panR = centred ? 1 : std::min(1.0, std::sqrt(2.0) * std::sin(ang));
    }
    bool held() const override { return loop; }
    bool fading() const override { return releasing; }
    double loudness() const override { return env * amp; }
    void bend(double s) override { double k = std::exp2(s / 12); step = step0 * k; step2 = step20 * k; }
    void release() override {
        if (t == 0 && !stolen) {
            // Pressed and let go before the first block: a short note, not nothing.
            atk = std::max(1, std::min(atk, (int)(0.02 * kSr)));
            length = std::min<int64_t>(length, atk + relLen);
            loop = false;
        } else if (!releasing) {
            releasing = true;
            relPos = 0;
            relFrom = t < atk ? 0.5 - 0.5 * std::cos(kPi * (double)t / atk) : env;
        }
    }
    void cut() override {
        if (stolen) return;
        stolen = true;
        if (t == 0) { length = 0; finished = true; return; }
        if (releasing) { relFrom *= 0.5 + 0.5 * std::cos(kPi * std::min(1.0, (double)relPos / relLen)); relPos = 0; }
        release();
        relLen = (int)(0.005 * kSr);
    }
    // Centred voices use l only; the board keeps them apart, as mixer.py does.
    void render(double* l, double* r, int n) override {
        const double *b = bright->data(), *d = dark->data();
        const int64_t fadeAt = length - relLen;
        for (int i = 0; i < n; ++i) {
            double target;
            if (!releasing && t >= fadeAt && !loop) release();
            if (releasing) {
                if (relPos >= relLen) break;
                env = relFrom * (0.5 + 0.5 * std::cos(kPi * relPos / relLen));
                ++relPos;
                target = loop ? cur : 0;
            } else {
                if (t >= length) break;
                if (t < atk) { env = 0.5 - 0.5 * std::cos(kPi * (double)t / atk); target = 1; }
                else if (loop) { env = 1; target = 1; }
                else { env *= envMult; target = cur * brightMult; }
                ++t;
            }
            cur += (target - cur) * 0.012;
            double e = env;
            if (breath || swell != 0) {
                if (breath) e *= 1 + 0.08 * std::sin(breathPhase);
                if (swell != 0) e *= 1 + swell * std::sin(breathPhase * 0.46);
                breathPhase += 5 * kTau / kSr;
            }
            int k = (int)pos, k1 = k + 1 >= kTable ? 0 : k + 1;
            double f = pos - k, sb = b[k] + (b[k1] - b[k]) * f, sd = d[k] + (d[k1] - d[k]) * f, s = sd + (sb - sd) * cur;
            if (vibInc != 0) { pos += step * (1 + vibDepth * std::sin(vibPhase)); vibPhase += vibInc; }
            else pos += step;
            while (pos >= kTable) pos -= kTable;
            if (detune != 0) {
                k = (int)pos2; k1 = k + 1 >= kTable ? 0 : k + 1; f = pos2 - k;
                s = (s + b[k] + (b[k1] - b[k]) * f) * 0.5;
                pos2 += step2;
                while (pos2 >= kTable) pos2 -= kTable;
            }
            if (noise != 0) { seed = (uint32_t)((1103515245ull * seed + 12345) & 0x7fffffff); s += ((double)seed / 0x3fffffff - 1) * noise; }
            s *= e * amp;
            if (centred) l[i] += s;
            else { l[i] += s * panL; r[i] += s * panR; }
        }
        if (length == 0 || (releasing ? relPos >= relLen : t >= length || (!loop && t > atk && env < 0.0006))) finished = true;
    }
};

// sfengine.py, class _SFVoice
struct SampleVoice : LiveVoice {
    std::shared_ptr<const Bank> bank;
    double pos, ratio, ratio0, gainL, gainR, atkInc, decMult, sus, relMult, lpA, lpZ = 0, env = 0;
    int64_t end, loopStart, loopEnd, loopLen, hold, stagePos = 0, age = 0;
    int mode, stage = 0;
    bool looping, lp, releasing = false, relPending = false, started = false;
    static constexpr double kFloor = 0.0004;
    // a: start end loopStart loopEnd mode ratio gainL gainR attack hold decMult sustain relMult delay lowpass relPending choke
    SampleVoice(const json& a, std::shared_ptr<const Bank> b) : bank(std::move(b)) {
        const int64_t size = (int64_t)bank->data.size();
        pos = (double)std::max<int64_t>(0, (int64_t)arg(a, 0));
        end = clamp<int64_t>((int64_t)arg(a, 1), 0, size);
        loopStart = std::max<int64_t>(0, (int64_t)arg(a, 2));
        loopEnd = std::min<int64_t>((int64_t)arg(a, 3), end);
        loopLen = loopEnd - loopStart;
        mode = (int)arg(a, 4);
        looping = (mode == 1 || mode == 3) && loopLen > 1;
        ratio0 = ratio = clamp(arg(a, 5, 1), 1e-6, 1e4);
        gainL = arg(a, 6) / 32768; gainR = arg(a, 7) / 32768;
        atkInc = 1 / std::max(1.0, arg(a, 8, 1));
        hold = (int64_t)arg(a, 9);
        decMult = clamp(arg(a, 10, 0.999), 0.0, 1.0); sus = arg(a, 11, 1); relMult = clamp(arg(a, 12, 0.999), 1e-9, 0.9999999);
        delay = std::max<int64_t>(0, (int64_t)arg(a, 13));
        lpA = arg(a, 14); lp = lpA > 0;
        relPending = arg(a, 15) != 0;
        choke = (int)arg(a, 16, -1);
    }
    bool fading() const override { return releasing; }
    double loudness() const override { return (releasing || stage ? env : 1) * (gainL + gainR) * 32768; }
    void bend(double s) override { ratio = ratio0 * std::exp2(s / 12); }
    void release() override {
        if (releasing) return;
        if (!started) { relPending = true; return; }
        releasing = true;
        if (mode == 3) looping = false;
    }
    void cut() override {
        if (!started) finished = true;
        releasing = true;
        relMult = std::min(relMult, 0.986);
    }
    void render(double* l, double* r, int n) override {
        const int16_t* d = bank->data.data();
        started = true;
        for (int i = 0; i < n;) {
            // One stretch in which the envelope follows a single rule.
            double mult = 1, add = 0, level = 0;
            int next = -1;
            int64_t k;
            if (releasing) {
                mult = relMult;
                if (env <= kFloor) { finished = true; return; }
                k = (int64_t)(std::log(kFloor / env) / std::log(mult)) + 1;
            } else if (stage == 0) {
                add = atkInc; k = (int64_t)std::ceil((1 - env) / add - 1e-9); next = 1; level = 1;
            } else if (stage == 1) {
                k = hold - stagePos; next = 2; level = 1;
            } else if (stage == 2) {
                double fl = std::max(sus, 1e-5);
                mult = decMult;
                k = env > fl && mult < 1 && mult > 0 ? (int64_t)std::ceil(std::log(fl / env) / std::log(mult) - 1e-9) : 0;
                next = 3; level = sus;
            } else {
                if (env <= 1e-5) { finished = true; return; }
                k = n - i;
            }
            const int stop = (int)std::min<int64_t>(n, i + std::max<int64_t>(0, k)), from = i;
            const int64_t lim = looping ? loopEnd : end;
            for (; i < stop; ++i) {
                if (pos >= (double)lim) {
                    if (!looping) { finished = true; return; }
                    pos = (double)loopStart + std::fmod(pos - (double)loopStart, (double)loopLen);
                }
                int64_t p = (int64_t)pos;
                double a = d[p], b = p + 1 < lim ? d[p + 1] : looping ? d[loopStart] : 0, s = (a + (b - a) * (pos - (double)p)) * env;
                if (lp) { lpZ += lpA * (s - lpZ); s = lpZ; }
                l[i] += s * gainL;
                r[i] += s * gainR;
                pos += ratio;
                env = env * mult + add;
            }
            if (stage == 1 && !releasing) stagePos += i - from;
            if (next >= 0 && i - from >= k) { stage = next; env = level; stagePos = 0; }
        }
        // Let go before it began: it still sounds for 23 ms, whatever the block.
        age += n;
        if (relPending && age >= 1024) { relPending = false; release(); }
    }
};

// sfengine.py, class _SynthDrumVoice
struct DrumVoice : LiveVoice {
    struct P { double inc, amp, ph; };
    std::vector<P> parts;
    double mult, amp, noise, env = 1;
    uint32_t rng;
    // a: decayMult amp noise rng; parts: [[inc, amp], ...]
    DrumVoice(const json& a, const json& ps) {
        mult = clamp(arg(a, 0, 0.99), 0.0, 0.99999); amp = arg(a, 1); noise = arg(a, 2); rng = (uint32_t)(uint64_t)clamp(arg(a, 3, 1), 0.0, 4294967295.0);
        if (!rng) rng = 1;
        for (auto& p : ps) parts.push_back({arg(p, 0), arg(p, 1), 0});
        perc = true;
    }
    double loudness() const override { return env * amp * 2; }
    void bend(double) override {}
    void release() override {}
    void cut() override { mult = std::min(mult, 0.985); }
    void render(double* l, double* r, int n) override {
        for (int i = 0; i < n; ++i) {
            if (env <= 1e-4) { finished = true; return; }
            double s = 0;
            for (auto& p : parts) { p.ph += p.inc; s += p.amp * std::sin(p.ph); }
            if (!parts.empty()) s /= (double)parts.size();
            if (noise > 0) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; s = s * (1 - noise) + ((double)rng / 2147483648.0 - 1) * noise; }
            s *= env * amp;
            l[i] += s;
            r[i] += s;
            env *= mult;
        }
        if (env <= 1e-4) finished = true;
    }
};

// ---- the room -----------------------------------------------------------------

struct Ring {
    std::vector<double> b;
    size_t i = 0;
    void size(double ms) { b.assign((size_t)std::max(1.0, std::floor(kSr * ms / 1000)), 0.0); }
    double& cur() { return b[i]; }
    void step() { if (++i >= b.size()) i = 0; }
};
struct Room {
    Ring comb[2][4], ap[2][2];
    double fb[2][4] = {{0}};
    double damp;
    explicit Room(double d) : damp(d) {
        const double c[4] = {25.3, 28.9, 32.2, 35.3}, a[2] = {5.0, 1.7};
        for (int s = 0; s < 2; ++s) {
            for (int k = 0; k < 4; ++k) comb[s][k].size(c[k] + s * 0.9);
            for (int k = 0; k < 2; ++k) ap[s][k].size(a[k] + s * 0.45);
        }
    }
    double side(int s, double x) {
        double y = 0;
        for (int k = 0; k < 4; ++k) {
            Ring& c = comb[s][k];
            double o = c.cur();
            fb[s][k] = o * (1 - damp) + fb[s][k] * damp;
            c.cur() = x + fb[s][k] * 0.84;
            c.step();
            y += o;
        }
        y *= 0.25;
        for (int k = 0; k < 2; ++k) { Ring& a = ap[s][k]; double o = a.cur(); a.cur() = y + o * 0.5; y = o - y * 0.5; a.step(); }
        return y;
    }
};

struct Settings { double master = 0.9, reverb = 0.25, echoMix = 0.32, echoFb = 0.42, echoMs = 300; bool reverbOn = false, echoOn = false, wide = true; };

struct FluidBus {
    const Fluid* f = nullptr;
    void *settings = nullptr, *synth = nullptr;
    int font = -1;
    ~FluidBus() { if (synth) f->delSynth(synth); if (settings) f->delSettings(settings); }
};

struct Bus {
    enum Kind { Mixer, Font, Guest, FluidKind } kind = Mixer;
    std::atomic<Bus*> parent{nullptr};
    std::vector<LiveVoice*> voices;
    Settings set;
    std::unique_ptr<Room> room;
    Ring wideL, wideR;
    std::vector<double> echoL, echoR;
    size_t echoPos = 0;
    LiveRack* rack = nullptr;
    double gain = -1, limit = 1;
    std::unique_ptr<FluidBus> fluid;
    explicit Bus(Kind k) : kind(k) {
        voices.reserve(kMaxVoices + 8);
        if (k == Mixer || k == Font) room = std::make_unique<Room>(k == Mixer ? 0.28 : 0.25);
        if (k == Mixer) { wideL.size(10); wideR.size(17); echoL.assign((size_t)(kSr * 1.2), 0); echoR = echoL; }
    }
    ~Bus() { for (auto* v : voices) delete v; delete rack; }
};

struct Cmd {
    enum Type : uint8_t { Add, Release, NoBend, Choke, Wheel, StopAll, Set, Rack, Open, Close, Fl } type = Add;
    Bus* bus = nullptr;
    LiveVoice* v[8] = {nullptr};
    int n = 0;
    uint64_t id = 0;
    double x = 0;
    Settings set;
    LiveRack* rack = nullptr;
    int fl[4] = {0};
    bool timed = false;
    int64_t pressed = 0, arrived = 0;
};
struct Trash { LiveVoice* v; LiveRack* rack; Bus* bus; };

// 44100 Hz to the card's rate: a windowed sinc, 48 taps, so 0.54 ms.
class Up {
public:
    static constexpr int kTaps = 48, kPhases = 256;
    void prepare(double rate) {
        step_ = kSr / rate;
        same_ = std::fabs(rate - kSr) < 0.5;
        const double cut = std::min(1.0, rate / kSr) * 0.96;
        auto bessel = [](double x) { double s = 1, t = 1; for (int k = 1; k < 30; ++k) { t *= x * x / (4.0 * k * k); s += t; } return s; };
        for (int p = 0; p <= kPhases; ++p) {
            double sum = 0;
            for (int k = 0; k < kTaps; ++k) {
                double t = k - kTaps / 2 + 1 - (double)p / kPhases, w = 2 * t / kTaps;
                double c = (std::fabs(t) < 1e-12 ? cut : std::sin(kPi * cut * t) / (kPi * t)) * (std::fabs(w) < 1 ? bessel(7.5 * std::sqrt(1 - w * w)) : 0);
                h_[p][k] = c;
                sum += c;
            }
            for (int k = 0; k < kTaps; ++k) h_[p][k] /= sum;
        }
        have_ = kTaps - 1; pos_ = 0;
        memset(in_, 0, sizeof in_);
    }
    bool same() const { return same_; }
    // How many new input frames n more output frames take.
    int need(int n) const { return std::max(0, (int)(pos_ + step_ * (n - 1)) + kTaps + 1 - have_); }
    void feed(const double* l, const double* r, int n) {
        n = std::min(n, kRoom - have_);
        for (int i = 0; i < n; ++i) { in_[0][have_ + i] = l[i]; in_[1][have_ + i] = r[i]; }
        have_ += n;
    }
    void take(float* l, float* r, int n) {
        for (int i = 0; i < n; ++i) {
            int k = (int)pos_;
            double f = (pos_ - k) * kPhases;
            int p = std::min((int)f, kPhases - 1);
            f -= p;
            const double *a = h_[p], *b = h_[p + 1], *x = in_[0] + k, *y = in_[1] + k;
            double sl = 0, sr = 0;
            for (int t = 0; t < kTaps; ++t) { double c = a[t] + (b[t] - a[t]) * f; sl += c * x[t]; sr += c * y[t]; }
            l[i] += (float)sl;
            r[i] += (float)sr;
            pos_ += step_;
        }
        int used = std::min((int)pos_, have_);
        for (auto& b : in_) memmove(b, b + used, sizeof(double) * (size_t)(have_ - used));
        have_ -= used;
        pos_ -= used;
    }
private:
    static constexpr int kRoom = 8192;           // 256 frames at an 8 kHz card, and some
    double step_ = 1, pos_ = 0, h_[kPhases + 1][kTaps] = {{0}}, in_[2][kRoom] = {{0}};
    int have_ = 0;
    bool same_ = true;
};

struct Timing {
    std::atomic<int64_t> count{0}, sum{0}, max{0};
    void add(int64_t ns) {                       // audio thread only
        count.fetch_add(1, std::memory_order_relaxed);
        sum.fetch_add(ns, std::memory_order_relaxed);
        if (ns > max.load(std::memory_order_relaxed)) max.store(ns, std::memory_order_relaxed);
    }
};
}  // namespace

struct LiveBoard::Impl {
    std::mutex m;                                // everything but the audio thread
    std::map<int, Bus*> buses;
    std::map<int, std::shared_ptr<const Bank>> banks;
    std::map<std::string, std::unique_ptr<Fluid>> libs;
    Spsc<Cmd> in{2048};
    Spsc<Trash> out{4096};
    std::atomic<uint64_t> dropped{0};
    Timing wait, key, way;
    std::atomic<int> sounding{0};
    // audio thread only
    std::vector<Bus*> active;
    std::vector<double> bufs = std::vector<double>((size_t)kChunk * 6);
    std::vector<float> fl = std::vector<float>((size_t)kChunk * 2);
    Up up;
    int64_t cbNs = 0;
    double blockSec = 0.01, rate = 48000;

    Impl() { active.reserve(64); up.prepare(rate); }
    ~Impl() {
        Cmd c;
        while (in.pop(c)) {
            for (int i = 0; i < c.n; ++i) delete c.v[i];
            delete c.rack;
            if (c.type == Cmd::Close) delete c.bus;
        }
        empty();
        for (auto& b : buses) delete b.second;
    }
    void empty() {
        Trash t;
        while (out.pop(t)) { delete t.v; delete t.rack; delete t.bus; }
    }
    // Lock held.
    void push(const Cmd& c) {
        if (in.push(c)) return;
        for (int i = 0; i < c.n; ++i) delete c.v[i];
        delete c.rack;
        ++dropped;
    }

    // ---- audio thread ----
    static void cutGroup(Bus& b, uint64_t id, int& need) {
        for (auto* x : b.voices) if (x->id == id && !x->stolen) { x->stolen = true; x->cut(); --need; }
    }
    // SFEngine._make_room
    static void makeRoom(Bus& b, int incoming) {
        int need = incoming - 24;
        for (auto* v : b.voices) if (!v->stolen) ++need;
        while (need > 0) {
            LiveVoice* best = nullptr;
            int bestRank = 9;
            double bestLoud = 0;
            for (auto* v : b.voices) {
                if (v->stolen || v->noBend) continue;
                int rank = v->fading() ? 0 : v->perc ? 1 : 2;
                double loud = v->loudness();
                if (!best || rank < bestRank || (rank == bestRank && loud < bestLoud)) { best = v; bestRank = rank; bestLoud = loud; }
            }
            if (!best) return;
            cutGroup(b, best->id, need);
        }
    }
    void times(const Cmd& c) {
        wait.add(cbNs - c.arrived);
        if (c.pressed > 0 && c.pressed <= c.arrived && c.arrived - c.pressed < 2000000000ll) { key.add(cbNs - c.pressed); way.add(c.arrived - c.pressed); }
    }
    void addVoices(Cmd& c) {
        Bus& b = *c.bus;
        if (b.kind == Bus::Mixer) {              // Mixer.add_voice
            LiveVoice *v = c.v[0], *quietest = nullptr, *oldest = nullptr, *victim = nullptr;
            int live = 0, plucked = 0;
            for (auto* x : b.voices) {
                if (x->stolen) continue;
                ++live;
                if (!x->held()) { ++plucked; if (!quietest || x->loudness() < quietest->loudness()) quietest = x; }
                else if (!oldest && !x->noBend) oldest = x;
            }
            if (!v->held() && plucked >= 14) victim = quietest;
            else if (live >= 24) victim = quietest ? quietest : oldest;
            if (victim) victim->cut();
        } else {
            LiveVoice* first = c.v[0];
            for (int i = 0; i < c.n; ++i) if (first->perc && c.v[i]->choke >= 0)
                for (auto* x : b.voices) if (x->perc && x->choke == c.v[i]->choke) x->cut();
            if (first->perc) {                   // SFEngine._add_perc_voice
                if (first->drumKey >= 0) {
                    // Of the earlier hits on this drum only the latest rings on.
                    uint64_t latest = 0;
                    for (auto* x : b.voices) if (x->perc && !x->stolen && x->drumKey == first->drumKey) latest = std::max(latest, x->id);
                    int none = 0;
                    for (auto* x : b.voices) if (x->perc && !x->stolen && x->drumKey == first->drumKey && x->id != latest) cutGroup(b, x->id, none);
                }
                int over = c.n - 8;
                for (auto* x : b.voices) if (x->perc && !x->stolen) ++over;
                while (over > 0) {
                    LiveVoice* q = nullptr;
                    for (auto* x : b.voices) if (x->perc && !x->stolen && (!q || x->loudness() < q->loudness())) q = x;
                    if (!q) break;
                    cutGroup(b, q->id, over);
                }
            }
            makeRoom(b, c.n);
        }
        for (int i = 0; i < c.n; ++i) {
            if ((int)b.voices.size() >= kMaxVoices) { out.push(Trash{c.v[i], nullptr, nullptr}); continue; }
            // A file is playing: every note the same short time late, instead of
            // each waiting for its block.
            if (c.timed) c.v[i]->delay += (int64_t)(std::max(0.0, blockSec - (double)(cbNs - c.arrived) * 1e-9) * kSr);
            b.voices.push_back(c.v[i]);
        }
        times(c);
    }
    void apply(Cmd& c) {
        Bus& b = *c.bus;
        switch (c.type) {
        case Cmd::Add: addVoices(c); break;
        case Cmd::Release: for (auto* v : b.voices) if (v->id == c.id) v->release(); break;
        case Cmd::NoBend: for (auto* v : b.voices) if (v->id == c.id) { v->noBend = true; v->bend(0); } break;
        case Cmd::Choke: for (auto* v : b.voices) if (v->id == c.id) v->cut(); break;
        case Cmd::Wheel: for (auto* v : b.voices) if (!v->noBend) v->bend(c.x); break;
        case Cmd::StopAll:
            for (auto* v : b.voices) { v->cut(); v->stolen = true; }
            if (b.fluid) b.fluid->f->soundsOff(b.fluid->synth, -1);
            break;
        case Cmd::Set: b.set = c.set; break;
        case Cmd::Rack:
            if (c.rack && b.rack) c.rack->adopt(*b.rack);
            std::swap(b.rack, c.rack);
            if (c.rack) out.push(Trash{nullptr, c.rack, nullptr});
            break;
        case Cmd::Open: if (active.size() < active.capacity()) active.push_back(c.bus); break;
        case Cmd::Close:
            active.erase(std::remove(active.begin(), active.end(), c.bus), active.end());
            for (auto* x : active) if (x->parent.load() == c.bus) x->parent.store(nullptr);
            out.push(Trash{nullptr, nullptr, c.bus});
            break;
        case Cmd::Fl: {
            if (!b.fluid) break;
            const Fluid& f = *b.fluid->f;
            void* s = b.fluid->synth;
            const int* a = c.fl;
            switch (a[0]) {
            case 0: f.noteon(s, a[1], a[2], a[3]); times(c); break;
            case 1: f.noteoff(s, a[1], a[2]); break;
            case 2: f.cc(s, a[1], a[2], a[3]); break;
            case 3: f.program(s, a[1], b.fluid->font, a[2], a[3]); break;
            case 4: f.setGen(s, a[1], a[2], (float)c.x); break;
            case 5: f.gain(s, (float)c.x); break;
            case 6: f.soundsOff(s, a[1]); break;
            case 7: f.notesOff(s, a[1]); break;
            case 8: f.bend(s, a[1], a[2]); break;
            case 9: f.sens(s, a[1], a[2]); break;
            case 10: f.reset(s); break;
            }
            break;
        }
        }
    }
    void voicesOf(Bus& b, double* l, double* r, double* pl, double* pr, int n) {
        for (auto* v : b.voices) {
            int skip = (int)std::min<int64_t>(n, v->delay);
            v->delay -= skip;
            if (v->finished || skip >= n) continue;
            if (b.kind == Bus::Mixer && !static_cast<ToneVoice*>(v)->centred) v->render(pl + skip, pr + skip, n - skip);
            else v->render(l + skip, r + skip, n - skip);
        }
        size_t k = 0;
        for (auto* v : b.voices) if (!v->finished || !out.push(Trash{v, nullptr, nullptr})) b.voices[k++] = v;
        b.voices.resize(k);
    }
    // OutputStage.finish; its times were per block, so they are kept per second.
    void finish(Bus& b, double* l, double* r, int n, double* outL, double* outR) {
        if (b.rack && b.rack->any()) b.rack->process(l, r, n);
        double peak = 0;
        for (int i = 0; i < n; ++i) peak = std::max(peak, std::max(std::fabs(l[i]), std::fabs(r[i])));
        peak *= b.set.master;
        const double want = peak > 0.98 ? 0.98 / peak : 1, per = (double)n / (b.kind == Bus::Mixer ? 512 : 1024);
        b.limit = want < b.limit ? want : std::min(want, b.limit + (1 - b.limit) * (1 - std::pow(0.92, per)) + 1e-4 * per);
        const double end = b.set.master * b.limit, start = b.gain < 0 ? end : b.gain;
        const int ramp = end < start && b.limit < 1 ? std::min(48, n) : n;
        const double st = (end - start) / ramp;
        double g = start;
        b.gain = end;
        for (int i = 0; i < n; ++i) {
            if (start == end || i >= ramp) g = end; else g += st;
            outL[i] += clamp(l[i] * g, -0.98, 0.98);
            outR[i] += clamp(r[i] * g, -0.98, 0.98);
        }
    }
    void block(double* outL, double* outR, int n) {
        std::fill(outL, outL + n, 0.0);
        std::fill(outR, outR + n, 0.0);
        double *l = &bufs[0], *r = &bufs[kChunk], *pl = &bufs[2 * kChunk], *pr = &bufs[3 * kChunk];
        int busy = 0;
        for (Bus* bp : active) {
            Bus& b = *bp;
            busy += (int)b.voices.size();
            if (b.kind == Bus::Guest) {
                // Its host is gone for the moment: keep the notes moving, unheard.
                if (!b.parent.load(std::memory_order_relaxed)) { std::fill(l, l + n, 0.0); std::fill(r, r + n, 0.0); voicesOf(b, l, r, pl, pr, n); }
                continue;
            }
            if (b.kind == Bus::FluidKind) {
                b.fluid->f->write(b.fluid->synth, n, fl.data(), 0, 2, fl.data(), 1, 2);
                for (int i = 0; i < n; ++i) { outL[i] += fl[(size_t)(2 * i)]; outR[i] += fl[(size_t)(2 * i + 1)]; }
                continue;
            }
            for (double* x : {l, r, pl, pr}) std::fill(x, x + n, 0.0);
            voicesOf(b, l, r, pl, pr, n);
            const Settings& s = b.set;
            const double wet = s.reverb, dry = 1 - wet * 0.5;
            if (b.kind == Bus::Font) {
                for (Bus* g : active) if (g->kind == Bus::Guest && g->parent.load(std::memory_order_relaxed) == bp) voicesOf(*g, l, r, pl, pr, n);
                if (s.reverbOn) for (int i = 0; i < n; ++i) { l[i] = l[i] * dry + b.room->side(0, l[i]) * wet; r[i] = r[i] * dry + b.room->side(1, r[i]) * wet; }
            } else if (!s.reverbOn && !s.echoOn && s.wide) {
                for (int i = 0; i < n; ++i) {
                    double c = l[i];
                    l[i] = c - 0.35 * b.wideL.cur() + pl[i];
                    r[i] = c - 0.35 * b.wideR.cur() + pr[i];
                    b.wideL.cur() = c; b.wideR.cur() = c;
                    b.wideL.step(); b.wideR.step();
                }
            } else {
                for (int i = 0; i < n; ++i) { double c = l[i]; l[i] = c + pl[i]; r[i] = c + pr[i]; }
                if (s.reverbOn) for (int i = 0; i < n; ++i) { double x = (l[i] + r[i]) * 0.5; l[i] = l[i] * dry + b.room->side(0, x) * wet; r[i] = r[i] * dry + b.room->side(1, x) * wet; }
                if (s.echoOn) {
                    const size_t size = b.echoL.size(), d = (size_t)clamp((int)(kSr * s.echoMs / 1000), 1, (int)size - 1);
                    for (int i = 0; i < n; ++i) {
                        size_t rp = b.echoPos >= d ? b.echoPos - d : b.echoPos + size - d;
                        double dl = b.echoL[rp], dr = b.echoR[rp];
                        b.echoL[b.echoPos] = (l[i] + r[i]) * 0.5 + dr * s.echoFb;
                        b.echoR[b.echoPos] = dl * s.echoFb;
                        l[i] += dl * s.echoMix;
                        r[i] += dr * s.echoMix;
                        if (++b.echoPos >= size) b.echoPos = 0;
                    }
                }
            }
            finish(b, l, r, n, outL, outR);
        }
        sounding.store(busy, std::memory_order_relaxed);
    }
};

LiveBoard::LiveBoard() : p_(std::make_unique<Impl>()) {}
LiveBoard::~LiveBoard() = default;
void LiveBoard::prepare(double rate) { p_->rate = rate; p_->up.prepare(rate); }
void LiveBoard::idle() { std::lock_guard<std::mutex> g(p_->m); p_->empty(); }

void LiveBoard::mix(float* l, float* r, int n) noexcept {
    Impl& p = *p_;
    AudioScope scope;
    DenormalGuard dn;
    p.cbNs = nowNs();
    p.blockSec = n / p.rate;
    Cmd c;
    while (p.in.pop(c)) p.apply(c);
    if (p.active.empty()) return;
    double *bl = &p.bufs[4 * kChunk], *br = &p.bufs[5 * kChunk];
    for (int done = 0; done < n;) {
        int m = std::min(n - done, kChunk);
        if (p.up.same()) {
            p.block(bl, br, m);
            for (int i = 0; i < m; ++i) { l[done + i] += (float)bl[i]; r[done + i] += (float)br[i]; }
        } else {
            for (int need = p.up.need(m); need > 0;) {
                int k = std::min(need, kChunk);
                p.block(bl, br, k);
                p.up.feed(bl, br, k);
                need -= k;
            }
            p.up.take(l + done, r + done, m);
        }
        done += m;
    }
}

bool LiveBoard::quick(const json& p) {
    auto i = p.find("o");
    if (i == p.end() || !i->is_string()) return true;
    const std::string& o = i->get_ref<const std::string&>();
    return !(o == "bank" || o == "fluid" || o == "stat");
}

json LiveBoard::status() {
    Impl& p = *p_;
    auto read = [](Timing& t, json& j, const char* name) {
        int64_t n = t.count.exchange(0), s = t.sum.exchange(0), m = t.max.exchange(0);
        j[name] = {{"n", n}, {"ms", n ? (double)s * 1e-6 / (double)n : 0.0}, {"maxMs", (double)m * 1e-6}};
    };
    json j = {{"dropped", p.dropped.load()}, {"voices", p.sounding.load()}, {"converterMs", p.up.same() ? 0.0 : 1000.0 * Up::kTaps / 2 / kSr}};
    read(p.wait, j, "wait");      // from arriving here to the callback that starts it
    read(p.key, j, "key");        // from the key hook to that callback
    read(p.way, j, "way");        // from the key hook to arriving here
    return j;
}

json LiveBoard::command(const json& p, int64_t arrived) {
    Impl& me = *p_;
    if (!p.is_object()) throw std::runtime_error("This live command is not an object.");
    auto text = [&](const char* k) { auto i = p.find(k); return i != p.end() && i->is_string() ? i->get<std::string>() : std::string(); };
    const std::string o = text("o");
    if (o == "stat") return status();
    if (o == "bank") {
        // Raw 16-bit samples: a stretch of a SoundFont, or a file the add-on wrote.
        const std::string path = text("path");
        const int64_t from = (int64_t)num(p, "at", 0), n = (int64_t)num(p, "n", 0);
        FILE* f = openUtf8(path, "rb");
        if (!f) throw std::runtime_error("The samples could not be read: " + path);
        std::unique_ptr<FILE, int (*)(FILE*)> closer(f, fclose);
        auto b = std::make_shared<Bank>();
#ifdef _WIN32
        bool ok = _fseeki64(f, 0, SEEK_END) == 0;
        const int64_t size = _ftelli64(f);
        ok = ok && _fseeki64(f, from, SEEK_SET) == 0;
#else
        bool ok = fseeko(f, 0, SEEK_END) == 0;
        const int64_t size = (int64_t)ftello(f);
        ok = ok && fseeko(f, from, SEEK_SET) == 0;
#endif
        if (ok && n > 0 && from >= 0 && from < size) {
            b->data.resize((size_t)std::min(n, (size - from) / 2));
            b->data.resize(fread(b->data.data(), 2, b->data.size(), f));
        }
        if (b->data.empty()) throw std::runtime_error("The samples could not be read: " + path);
        const size_t got = b->data.size();
        std::lock_guard<std::mutex> g(me.m);
        me.banks[whole(p, "k", 0)] = std::move(b);
        return {{"frames", got}};
    }
    if (o == "fluid") {
        const std::string lib = text("lib"), font = text("font");
        std::string err;
        Fluid* f;
        {
            std::lock_guard<std::mutex> g(me.m);
            auto i = me.libs.find(lib);
            if (i == me.libs.end()) {
                auto x = std::make_unique<Fluid>();
                if (!x->load(lib, err)) throw std::runtime_error(err);
                i = me.libs.emplace(lib, std::move(x)).first;
            }
            f = i->second.get();
        }
        auto b = std::make_unique<Bus>(Bus::FluidKind);
        b->fluid = std::make_unique<FluidBus>();
        FluidBus& fb = *b->fluid;
        fb.f = f;
        fb.settings = f->newSettings();
        if (!fb.settings) throw std::runtime_error("FluidSynth did not start.");
        f->setnum(fb.settings, "synth.sample-rate", kSr);
        f->setint(fb.settings, "synth.polyphony", whole(p, "poly", 256));
        f->setnum(fb.settings, "synth.gain", num(p, "gain", 0.6));
        f->setint(fb.settings, "synth.midi-channels", whole(p, "channels", 16));
        fb.synth = f->newSynth(fb.settings);
        if (!fb.synth) throw std::runtime_error("FluidSynth did not start.");
        fb.font = f->sfload(fb.synth, font.c_str(), 1);
        if (fb.font < 0) throw std::runtime_error("FluidSynth could not load " + font);
        json found = json::array();
        if (void* sf = f->getSfont(fb.synth, fb.font)) {
            f->iterStart(sf);
            while (void* q = f->iterNext(sf)) found.push_back({f->bankOf(q), f->numOf(q)});
        }
        // The first block FluidSynth ever makes is slow; not while a note waits.
        std::vector<float> dry(1024);
        for (int i = 0; i < 4; ++i) f->write(fb.synth, 256, dry.data(), 0, 2, dry.data(), 1, 2);
        std::lock_guard<std::mutex> g(me.m);
        const int id = whole(p, "b", 0);
        if (me.buses.count(id)) throw std::runtime_error("This sound output exists already.");
        Cmd c;
        c.type = Cmd::Open;
        c.bus = b.get();
        me.buses[id] = b.release();
        me.push(c);
        return {{"presets", found}};
    }

    std::unique_ptr<LiveVoice> made[8];
    Cmd c;
    c.arrived = arrived;
    { auto i = p.find("t"); if (i != p.end() && i->is_number_integer()) c.pressed = i->get<int64_t>(); }
    c.timed = whole(p, "f", 0) != 0;
    std::lock_guard<std::mutex> g(me.m);
    me.empty();
    const int busId = whole(p, "b", 0);
    if (o == "bus") {
        const int kind = whole(p, "kind", 0);
        if (me.buses.count(busId)) return json::object();
        if (kind < 0 || kind > 2) throw std::runtime_error("There is no such kind of sound output.");
        c.type = Cmd::Open;
        c.bus = new Bus((Bus::Kind)kind);
        me.buses[busId] = c.bus;
        me.push(c);
        return json::object();
    }
    if (o == "unbank") { me.banks.erase(whole(p, "k", 0)); return json::object(); }
    auto found = me.buses.find(busId);
    if (found == me.buses.end()) throw std::runtime_error("There is no such sound output.");
    c.bus = found->second;
    const Bus::Kind kind = c.bus->kind;
    if (o == "bye") {
        // Guests first: they must not point at a bus that is about to go.
        for (auto& b : me.buses) if (b.second->parent.load() == c.bus) b.second->parent.store(nullptr);
        me.buses.erase(found);
        c.type = Cmd::Close;
    } else if (o == "into") {
        auto i = me.buses.find(whole(p, "p", -1));
        c.bus->parent.store(i == me.buses.end() ? nullptr : i->second);
        return json::object();
    } else if (o == "m") {
        if (kind != Bus::Mixer) throw std::runtime_error("This sound output does not take tones.");
        std::vector<double> pt;
        for (auto& x : list(p, "pt")) if (pt.size() < 256) pt.push_back(x.is_number() ? x.get<double>() : 0);
        if (pt.empty()) pt.push_back(1);
        made[0] = std::make_unique<ToneVoice>(list(p, "a"), pt);
        if (double x = num(p, "x", 0)) made[0]->bend(x);
        c.n = 1;
    } else if (o == "s") {
        if (kind != Bus::Font && kind != Bus::Guest) throw std::runtime_error("This sound output does not take samples.");
        const double wheel = num(p, "x", 0);
        for (auto& a : list(p, "vs")) {
            if (c.n >= 8) break;
            auto k = me.banks.find((int)arg(a, 17, whole(p, "k", 0)));
            if (k == me.banks.end()) throw std::runtime_error("The samples of this sound are not loaded.");
            made[c.n] = std::make_unique<SampleVoice>(a, k->second);
            made[c.n]->perc = whole(p, "p", 0) != 0;
            made[c.n]->drumKey = whole(p, "d", -1);
            made[c.n]->bend(wheel);
            ++c.n;
        }
        if (!c.n) return json::object();
    } else if (o == "y") {
        if (kind != Bus::Font) throw std::runtime_error("This sound output does not take drums.");
        made[0] = std::make_unique<DrumVoice>(list(p, "a"), list(p, "pt"));
        made[0]->drumKey = whole(p, "d", -1);
        made[0]->choke = whole(p, "c", -1);
        c.n = 1;
    } else if (o == "r") {
        c.type = Cmd::Release;
    } else if (o == "n") {
        c.type = Cmd::NoBend;
    } else if (o == "c") {
        c.type = Cmd::Choke;
    } else if (o == "w") {
        c.type = Cmd::Wheel;
        c.x = clamp(num(p, "x", 0), -48.0, 48.0);
    } else if (o == "x") {
        c.type = Cmd::StopAll;
    } else if (o == "set") {
        c.type = Cmd::Set;
        Settings& s = c.set;
        s.master = clamp(num(p, "master", 0.9), 0.0, 1.0);
        s.reverbOn = num(p, "rv", 0) != 0; s.reverb = clamp(num(p, "rvMix", 0.25), 0.0, 0.9);
        s.echoOn = num(p, "ec", 0) != 0; s.echoMix = clamp(num(p, "ecMix", 0.32), 0.0, 0.9);
        s.echoFb = clamp(num(p, "ecFb", 0.42), 0.0, 0.9); s.echoMs = clamp(num(p, "ecMs", 300), 1.0, 1100.0);
        s.wide = num(p, "wide", 1) != 0;
    } else if (o == "rack") {
        c.type = Cmd::Rack;
        c.rack = p.contains("rack") && p["rack"].is_object() ? new LiveRack(p["rack"]) : nullptr;
    } else if (o == "f") {
        c.type = Cmd::Fl;
        for (auto& a : list(p, "c")) {
            for (size_t i = 0; i < 4; ++i) c.fl[i] = (int)arg(a, i);
            c.x = c.fl[0] == 4 ? arg(a, 3) : c.fl[0] == 5 ? arg(a, 1) : 0;
            me.push(c);
        }
        return json::object();
    } else {
        throw std::runtime_error("There is no live command called " + o + ".");
    }
    c.id = (uint64_t)num(p, "v", 0);
    for (int i = 0; i < c.n; ++i) { c.v[i] = made[i].release(); c.v[i]->id = c.id; }
    me.push(c);
    return json::object();
}

}  // namespace mq
