// A recorded solo violin: real bow attacks, loops that keep the player's
// vibrato, bowed-over (legato) notes with a slide of the finger, and exact
// tuning, because the measured pitch curve of every recording is taken out
// and put back as deep as the vibrato setting asks.
#pragma once
#include <memory>
#include <string>
#include <vector>
#include "filters.h"
#include "host/plugin.h"

namespace mq {

struct ViolinData {
    struct Zone { int key = 0; bool soft = false; uint32_t start = 0, frames = 0, loopA = 0, loopB = 0; double tune = 0, depth = 0; std::vector<float> curve; };
    std::vector<float> pcm;
    std::vector<Zone> zones;                 // by key, the loud one of a key first
    double rate = 44100;
    int hop = 220;
    // Main thread; decoded once and kept, since every violin shares it. Null
    // with a reason when the recordings are missing.
    static const ViolinData* get(std::string& err);
};

class BowedViolin {
public:
    struct Settings { float attack, release, vibrato, vibratoDelay, glide, cutoff; };  // s, s, cents, s, s, Hz
    void prepare(double sr);
    void clear();
    void note(const ViolinData&, const NoteEvent&, const Settings&);
    void pedal(bool down);
    void render(const ViolinData&, float* const* out, int n, const Settings&, double bendCents, float wheel);  // adds
private:
    static constexpr int kV = 16;
    struct Voice {
        const ViolinData::Zone* z = nullptr;
        bool on = false, held = false, choke = false, slur = false;
        int32_t id = 0; int64_t born = 0, offAt = 0;
        double pos = 0, cur = 0, target = 0, step = 0, t = 0, vibPh = 0;
        float vel = 0, gain = 0, env = 0, g = 0, tone = 0, fadeIn = 0, rel = 0;
        Svf f;
    };
    void control(const ViolinData&, Voice&, int n, const Settings&, double bend, float wheel);
    void letGo(Voice& v) { v.on = v.held = false; v.offAt = now_; }
    Voice v_[kV];
    double sr_ = 48000;
    int64_t now_ = 0;
    int last_ = -1, turn_ = 0;
    bool pedal_ = false;
};

}  // namespace mq
