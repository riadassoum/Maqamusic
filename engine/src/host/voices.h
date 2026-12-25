// Turns voices with exact pitches into what a plug-in understands.
//
// PerNote:  every note carries its own tuning (VST3 note expression, CLAP).
// Channels: one MIDI channel per sounding voice, pitch by that channel's bend.
// Mono:     a single bend for everything; right for one note at a time.
// NoteOn:   the tuning is a field of the note-on and cannot change afterwards.
// None:     nothing works; notes sound at the nearest piano key.
//
// Exactly one mechanism is used per plug-in: one that honours two of them at
// once would detune twice.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <string>
#include "host/plugin.h"

namespace mq::host {

struct VoiceSink {
    virtual ~VoiceSink() = default;
    virtual void on(int frame, int ch, int key, float vel, int32_t noteId, double cents) = 0;
    virtual void off(int frame, int ch, int key, float vel, int32_t noteId) = 0;
    virtual void choke(int frame, int ch, int key, int32_t noteId) { off(frame, ch, key, 0, noteId); }
    virtual void tune(int frame, int ch, int key, int32_t noteId, double semitones) {}
    virtual void bend(int frame, int ch, double normalised) {}  // -1..1
    virtual void cc(int frame, int ch, int cc, float value) {}  // 0..127 plus 128 = channel pressure
};

class VoiceRouter {
public:
    enum Mode { PerNote, Channels, Mono, NoteOn, None };

private:
    struct Voice { bool used = false, held = false; int32_t id = 0, noteId = 0; int key = 0, ch = 0; double cents = 0; uint64_t seq = 0; };
    struct Channel { bool usable = false; int held = 0; uint64_t released = 0; double cents = 0; double sent = NAN; };
    static constexpr int kVoices = 256;
    Voice voices[kVoices];
    Channel chans[16];
    Mode mode = PerNote;
    double range = 2, wheel = 0;
    uint64_t seq = 0;
    int32_t nextId = 1;

    // A held voice wins over a released one with the same id, then the newest.
    Voice* find(int32_t id) {
        Voice* best = nullptr;
        for (auto& v : voices) {
            if (!v.used || v.id != id) continue;
            if (!best || (v.held != best->held ? v.held : v.seq > best->seq)) best = &v;
        }
        return best;
    }
    Voice& freeSlot(VoiceSink& s, int frame) {
        Voice* old = nullptr;
        for (auto& v : voices) {
            if (!v.used) return v;
            if (!old || (v.held != old->held ? !v.held : v.seq < old->seq)) old = &v;
        }
        if (old->held) release(*old, s, frame, 0, false);
        return *old;
    }
    void release(Voice& v, VoiceSink& s, int frame, float vel, bool choke) {
        if (choke) s.choke(frame, v.ch, v.key, v.noteId);
        else s.off(frame, v.ch, v.key, vel, v.noteId);
        v.held = false;
        v.seq = ++seq;
        auto& c = chans[v.ch];
        if (c.held > 0) --c.held;
        c.released = seq;
    }
    bool keyHeld(int ch, int key) const {
        for (auto& v : voices) if (v.used && v.held && v.ch == ch && v.key == key) return true;
        return false;
    }
    double bendFor(double cents) const { return std::max(-1.0, std::min(1.0, (cents / 100 + wheel * 2) / range)); }
    void sendBend(VoiceSink& s, int frame, int ch) {
        double b = bendFor(chans[ch].cents);
        if (b == chans[ch].sent) return;
        chans[ch].sent = b;
        s.bend(frame, ch, b);
    }
    int pickChannel(VoiceSink& s, int frame, int key, double cents) {
        // Free channels first. One that already has the right bend costs nothing
        // and cannot disturb a tail; otherwise take the one silent for longest.
        int same = -1, oldest = -1;
        for (int c = 0; c < 16; ++c) {
            if (!chans[c].usable || chans[c].held) continue;
            if (same < 0 && chans[c].cents == cents) same = c;
            if (oldest < 0 || chans[c].released < chans[oldest].released) oldest = c;
        }
        if (same >= 0) return same;
        if (oldest >= 0) return oldest;
        for (int c = 0; c < 16; ++c)
            if (chans[c].usable && chans[c].cents == cents && !keyHeld(c, key)) return c;
        Voice* first = nullptr;
        for (auto& v : voices) if (v.used && v.held && (!first || v.seq < first->seq)) first = &v;
        if (!first) return 0;
        int ch = first->ch;
        for (auto& v : voices) if (v.used && v.held && v.ch == ch) release(v, s, frame, 0, true);
        return ch;
    }

public:
    // usableMask: the channels notes may use; in Channels mode each of them must
    // have a bend of its own.
    void setup(Mode m, uint32_t usableMask, double bendRange) {
        mode = m;
        range = bendRange;
        for (int c = 0; c < 16; ++c) { chans[c] = Channel(); chans[c].usable = usableMask >> c & 1; }
        for (auto& v : voices) v = Voice();
        wheel = 0;
    }
    Mode currentMode() const { return mode; }
    double bendRange() const { return range; }
    bool usable(int ch) const { return chans[ch].usable; }

    void note(const NoteEvent& e, VoiceSink& s) {
        int key = std::max(0, std::min(127, int(e.key)));
        double cents = double(e.cents) + 100.0 * (e.key - key);
        switch (e.type) {
        case NoteEvent::On: {
            if (Voice* v = find(e.voiceId)) if (v->held) release(*v, s, e.frame, 0, false);
            Voice& v = freeSlot(s, e.frame);
            int ch = 0;
            if (mode == Channels) ch = pickChannel(s, e.frame, key, cents);
            else {
                // Two voices on one key (say E and E half-flat): a second channel
                // keeps plug-ins that match note-offs by key from mixing them up.
                while (ch < 15 && chans[ch + 1].usable && keyHeld(ch, key)) ++ch;
                if (keyHeld(ch, key)) ch = 0;
            }
            v.used = v.held = true;
            v.id = e.voiceId;
            v.noteId = nextId;
            nextId = nextId >= 0x3FFFFFFF ? 1 : nextId + 1;
            v.key = key;
            v.ch = ch;
            v.cents = cents;
            v.seq = ++seq;
            ++chans[ch].held;
            if (mode == Channels) { chans[ch].cents = cents; sendBend(s, e.frame, ch); }
            else if (mode == Mono) { chans[0].cents = cents; sendBend(s, e.frame, 0); }
            s.on(e.frame, ch, key, e.velocity, v.noteId, mode == NoteOn ? cents : 0);
            if (mode == PerNote) s.tune(e.frame, ch, key, v.noteId, cents / 100 + wheel * 2);
            break;
        }
        case NoteEvent::Off:
        case NoteEvent::Choke:
            if (Voice* v = find(e.voiceId)) if (v->held) release(*v, s, e.frame, e.velocity, e.type == NoteEvent::Choke);
            break;
        case NoteEvent::Tune:
            if (Voice* v = find(e.voiceId)) {
                v->cents = double(e.cents) + 100.0 * (e.key - v->key);
                if (mode == PerNote) s.tune(e.frame, v->ch, v->key, v->noteId, v->cents / 100 + wheel * 2);
                else if (mode == Channels && (v->held || !chans[v->ch].held)) { chans[v->ch].cents = v->cents; sendBend(s, e.frame, v->ch); }
                else if (mode == Mono && v->held) { chans[0].cents = v->cents; sendBend(s, e.frame, 0); }
            }
            break;
        }
    }

    void controller(const CcEvent& e, VoiceSink& s) {
        if (e.cc == 129) {
            wheel = e.value;
            if (mode == PerNote) { for (auto& v : voices) if (v.used) s.tune(e.frame, v.ch, v.key, v.noteId, v.cents / 100 + wheel * 2); }
            else if (mode == Channels) { for (int c = 0; c < 16; ++c) if (chans[c].usable) sendBend(s, e.frame, c); }
            else sendBend(s, e.frame, 0);
            return;
        }
        // Voices are spread over channels, so a pedal has to reach all of them.
        for (int c = 0; c < 16; ++c) if (chans[c].usable) s.cc(e.frame, c, e.cc, e.value);
    }

    void allOff(VoiceSink& s) {
        for (auto& v : voices) {
            if (v.used && v.held) release(v, s, 0, 0, true);
            v.used = false;
        }
        for (int c = 0; c < 16; ++c) if (chans[c].usable) { s.cc(0, c, 64, 0); s.cc(0, c, 120, 0); s.cc(0, c, 123, 0); }
        for (auto& c : chans) { c.held = 0; c.sent = NAN; }
        wheel = 0;
    }
};

// Visits notes and controllers in time order: controllers first at equal times,
// so a pedal or wheel is in force for the note that comes with it.
template <class F>
void inOrder(const ProcessData& d, F&& f) {
    int n = 0, c = 0;
    while (n < d.noteCount || c < d.ccCount) {
        if (c < d.ccCount && (n >= d.noteCount || d.ccs[c].frame <= d.notes[n].frame)) f(nullptr, &d.ccs[c++]);
        else f(&d.notes[n++], nullptr);
    }
}

inline VoiceRouter::Mode modeOf(const std::string& route) {
    return route == "expression" ? VoiceRouter::PerNote : route == "bend" || route == "mpe" ? VoiceRouter::Channels : route == "mono" || route == "copies" ? VoiceRouter::Mono
         : route == "noteon" ? VoiceRouter::NoteOn : VoiceRouter::None;
}
inline const char* microtuningOf(const std::string& route) {
    return route == "expression" || route == "noteon" ? "per-note" : route == "bend" || route == "mpe" ? "pitch-bend" : route == "copies" ? "copies" : route == "mono" ? "mono" : "none";
}

// The MPE configuration message. Many synthesizers whose bend moves everything
// at once bend each note alone after it: channel 1 leads, 2 to 16 carry notes.
inline void sendMpe(VoiceSink& s, bool on) {
    s.cc(0, 0, 101, 0);
    s.cc(0, 0, 100, 6 / 127.f);
    s.cc(0, 0, 6, on ? 15 / 127.f : 0);
}
constexpr double kMpeRange = 48;  // semitones, unless told otherwise

inline int bend14(double b) { return std::max(0, std::min(16383, int(std::lround(8192 + b * 8192)))); }

}  // namespace mq::host
