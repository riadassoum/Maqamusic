// The sound of every test instrument: one pure sine per voice, so the pitch can
// be measured to a fraction of a cent. MQT_FLAGS decides what it listens to.
#pragma once
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#ifdef _WIN32
#include <windows.h>
#else
#include <unistd.h>
#endif

enum : unsigned {
    kBend = 1,         // pitch bend, per channel
    kGlobalBend = 2,   // pitch bend of any channel moves every voice
    kExpression = 4,   // note expression tuning
    kNoteOn = 8,       // tuning inside the note-on
    kNoise = 16,       // no pitch to measure
    kSilent = 32,
    kOneChannel = 64,  // hears channel 1 only
    kSingle = 128,     // VST3: component and controller in one object
    kTrouble = 256,    // parameter "Trouble" crashes or hangs the audio thread
    kMpe = 1024,       // with kGlobalBend: per channel once the MPE message arrives
    kDecay = 512,      // plucked: dies away within half a second
};
#ifndef MQT_FLAGS
#define MQT_FLAGS (kBend)
#endif
#ifndef MQT_RANGE
#define MQT_RANGE 2.0   // semitones of a full pitch bend, before any RPN
#endif
#ifndef MQT_NAME
#define MQT_NAME "Test"
#endif
// 0 instrument, 1 gain effect, 2 gain effect with 256 samples of latency,
// 3 crashes on load, 4 hangs on load, 5 loads slowly
#ifndef MQT_KIND
#define MQT_KIND 0
#endif
constexpr unsigned kFlags = MQT_FLAGS;
constexpr int kKind = MQT_KIND;
constexpr bool kInstrument = kKind == 0 || kKind >= 3;
constexpr int kLatency = kKind == 2 ? 256 : 0;

inline void napMs(int ms) {
#ifdef _WIN32
    Sleep(DWORD(ms));
#else
    usleep(useconds_t(ms) * 1000);
#endif
}
inline void crashNow() { *reinterpret_cast<volatile int*>(uintptr_t(8)) = 1; }
inline void hangNow() { for (;;) napMs(1000); }
inline void onLoad() {
    if (kKind == 3) crashNow();
    if (kKind == 4) hangNow();
    if (kKind == 5) napMs(3000);
}

struct Synth {
    struct Voice { bool on = false, held = false; int ch = 0, key = 0, id = -1; double phase = 0, cents = 0, expr = 0, amp = 0, level = 0; };
    Voice v[64];
    double rate = 48000, bend[16] = {}, range[16];
    int rpn[16];
    bool mpe = false;
    // Parameters, 0..1.
    double volume = 0.5, trouble = 0, mode = 0;
    float delay[2][256] = {};
    int at = 0;
    uint32_t seed = 1;

    Synth() { for (int i = 0; i < 16; ++i) { range[i] = MQT_RANGE; rpn[i] = -1; } }
    void on(int ch, int key, double vel, int id, double cents) {
        if ((kFlags & kOneChannel) && ch) return;
        Voice* best = &v[0];
        for (auto& x : v) if (!x.on) { best = &x; break; } else if (x.level < best->level) best = &x;
        *best = Voice();
        best->on = best->held = true;
        best->ch = ch;
        best->key = key;
        best->id = id;
        best->amp = vel;
        if (kFlags & kNoteOn) best->cents = cents;
    }
    void off(int ch, int key, int id) {
        for (auto& x : v) if (x.held && (id >= 0 && x.id >= 0 ? x.id == id : x.ch == ch && x.key == key)) x.held = false;
    }
    void tune(int ch, int key, int id, double semis) {
        if (!(kFlags & kExpression)) return;
        // Adds to a note-on tuning: the trap a host falls into when it sends both.
        for (auto& x : v) if (x.on && (id >= 0 ? x.id == id : x.ch == ch && x.key == key)) x.expr = semis;
    }
    void wheel(int ch, double b) {  // -1..1
        if (mpe) bend[ch & 15] = b;
        else if (kFlags & kGlobalBend) for (auto& x : bend) x = b;
        else if (kFlags & kBend) bend[ch & 15] = b;
    }
    void midi(const uint8_t* d) {
        int s = d[0] & 0xF0, ch = d[0] & 15;
        if (s == 0x90 && d[2]) on(ch, d[1], d[2] / 127.0, -1, 0);
        else if (s == 0x80 || s == 0x90) off(ch, d[1], -1);
        else if (s == 0xE0) wheel(ch, ((d[1] | d[2] << 7) - 8192) / 8192.0);
        else if (s == 0xB0) {
            if (d[1] == 101) rpn[ch] = d[2] ? -1 : -2;
            else if (d[1] == 100) rpn[ch] = rpn[ch] == -2 && (d[2] == 0 || d[2] == 6) ? d[2] : -1;
            else if (d[1] == 6 && rpn[ch] == 0 && !kFixedRange) range[ch] = d[2];
            else if (d[1] == 6 && rpn[ch] == 6 && (kFlags & kMpe)) { mpe = d[2] > 0; for (auto& x : range) x = mpe ? 48 : MQT_RANGE; }
            else if (d[1] == 120 || d[1] == 123) for (auto& x : v) if (x.ch == ch) x.held = false;
        }
    }
    void reset() { for (auto& x : v) x = Voice(); memset(delay, 0, sizeof delay); }
#ifdef MQT_FIXED_RANGE
    static constexpr bool kFixedRange = true;
#else
    static constexpr bool kFixedRange = false;
#endif
    double gain() const { return volume * 2 * (mode < 0.25 ? 1 : mode < 0.75 ? 0.5 : 0.25); }

    void render(const float* const* in, float* const* out, int from, int to) {
        if (kFlags & kTrouble) { if (trouble > 0.25 && trouble < 0.35) { trouble = 0; napMs(600); } if (trouble > 0.9) hangNow(); if (trouble > 0.4) crashNow(); }
        if (!kInstrument) {
            for (int i = from; i < to; ++i) {
                for (int c = 0; c < 2; ++c) {
                    float x = float(in && in[c] ? in[c][i] * gain() : 0);
                    if (kLatency) { float y = delay[c][at]; delay[c][at] = x; x = y; }
                    out[c][i] = x;
                }
                if (kLatency) at = (at + 1) % 256;
            }
            return;
        }
        for (int i = from; i < to; ++i) {
            double s = 0;
            for (auto& x : v) {
                if (!x.on) continue;
                double f = 440 * std::pow(2, (x.key - 69 + x.cents / 100 + x.expr + bend[x.ch] * range[x.ch]) / 12);
                x.phase += f / rate;
                x.phase -= std::floor(x.phase);
                x.level += ((x.held ? 1.0 : 0.0) - x.level) * (x.held ? 0.01 : 0.0005);
                if (kFlags & kDecay) x.amp *= 0.99985;
                if (!x.held && x.level < 1e-4) x.on = false;
                double w = std::sin(2 * 3.14159265358979323846 * x.phase);
                if (kFlags & kNoise) { seed = seed * 1664525 + 1013904223; w = double(seed) / 2147483648.0 - 1; }
                s += w * x.amp * x.level * 0.2;
            }
            if (kFlags & kSilent) s = 0;
            out[0][i] = out[1][i] = float(s * gain());
        }
    }

    // Shared parameter texts: volume in dB, trouble as a number, mode as words.
    static constexpr int kParams = (kFlags & kTrouble) ? 3 : 2;
    static const char* name(int i) { const char* n[] = {"Volume", "Mode", "Trouble"}; return n[i]; }
    double& param(int i) { return i == 0 ? volume : i == 1 ? mode : trouble; }
    static void show(int i, double x, char* b, size_t n) {
        if (i == 0) { if (x <= 0) snprintf(b, n, "-inf dB"); else snprintf(b, n, "%.1f dB", 20 * std::log10(x * 2)); }
        else if (i == 1) snprintf(b, n, "%s", x < 0.25 ? "Loud" : x < 0.75 ? "Medium" : "Soft");
        else snprintf(b, n, "%.2f", x);
    }
    void program(int i) { volume = i == 0 ? 0.5 : i == 1 ? 0.25 : 1.0; }
};
static const char* const kPrograms[] = {"First", "Second", "Third"};

#ifdef _WIN32
// The smallest window that proves an editor works: one button.
struct Gui {
    HWND h = nullptr;
    int w = 320, ht = 120;
    bool open(void* parent) {
        h = CreateWindowExW(0, L"BUTTON", L"Test button", WS_CHILD | WS_VISIBLE | WS_TABSTOP, 0, 0, w, ht, static_cast<HWND>(parent), nullptr, GetModuleHandleW(nullptr), nullptr);
        return h != nullptr;
    }
    void close() { if (h) DestroyWindow(h); h = nullptr; }
    void size(int a, int b) { w = a; ht = b; if (h) MoveWindow(h, 0, 0, a, b, TRUE); }
};
#endif
