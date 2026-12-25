// Sample playback shared by the SoundFont player and the sampler: zones are
// what both file formats boil down to.
#pragma once
#include <memory>
#include <string>
#include <vector>
#include "builtin.h"

namespace mq {

struct Env { float delay = 0, attack = 0, hold = 0, decay = 0, sustain = 1, release = 0.01f; };  // seconds; sustain as gain
struct Zone {
    std::shared_ptr<const void> keep;      // whoever owns the samples
    const float* data = nullptr;           // mono
    const float* dataR = nullptr;          // right side of a stereo sample
    double rate = 44100;
    uint32_t start = 0, end = 0, loopStart = 0, loopEnd = 0;
    enum Loop : uint8_t { None, Forever, UntilRelease, OneShot } loop = None;
    int loKey = 0, hiKey = 127;
    float loVel = 0, hiVel = 1;
    double root = 60, tune = 0, track = 100;   // tune in cents, track in cents per key
    float gain = 1, pan = 0;
    float velTrack = 1;                    // 1 = loudness follows velocity, 0 = not at all
    Env amp, mod;
    float cutoff = 0, resonance = 0;       // Hz (0 = open), dB
    float modToPitch = 0, modToCutoff = 0; // cents
    float vibRate = 0, vibDelay = 0, vibDepth = 0;  // Hz, s, cents
    float lfoRate = 0, lfoDelay = 0, lfoToPitch = 0, lfoToCutoff = 0, lfoToGain = 0;  // cents, cents, dB
    int group = 0, offBy = 0;              // exclusive classes
    int seqLength = 1, seqPos = 1;         // round robin
    float loRand = 0, hiRand = 1;
    int trigger = 0;                       // 0 attack, 1 release
};

// Weights of the eight samples around a position, from three before it to four
// after; frac 0..1. The first call builds the table, so make it off the audio thread.
const float* sincRow(double frac);

class ZoneSynth {
public:
    static constexpr int kVoices = 96;
    void prepare(double sr);
    // Audio thread. The caller keeps the zones alive as long as voices may ring;
    // sounding notes finish with the zones they began with.
    void setZones(const std::vector<Zone>* z) { zones_ = z; }
    void note(const NoteEvent& e);
    void cc(int num, float v);
    void kill();
    void render(float* const* out, int n);     // adds
    int sounding() const;
    // Multipliers and offsets the instrument exposes as parameters.
    float attackScale = 1, releaseScale = 1, cutoffShift = 0, vibrato = 0, vibratoRate = 5.5f, glide = 0;
    float velCurve = 1;

private:
    struct Voice {
        const Zone* z = nullptr;
        int32_t id = 0; int key = 0; int64_t age = 0;
        bool on = false, held = false, choking = false;  // held: key up, pedal down
        double pos = 0;
        double cents = 0, target = 0;     // from the zone's root, all tuning included
        float gl = 0, gr = 0, vel = 0;
        int stage = 0; double level = 0, t = 0;          // amplitude envelope
        int mstage = 0; double mlevel = 0, mt = 0;
        double vibPh = 0, lfoPh = 0, vibT = 0;
        float z1l = 0, z2l = 0, z1r = 0, z2r = 0;
        float a1 = 0, a2 = 0, a3 = 0, k = 0; bool filter = false;
        float relFrom = 1;
        bool fresh = true;
    };
    void start(const Zone& z, const NoteEvent& e);
    void release(Voice& v);
    bool stepEnv(const Env& e, int& stage, double& level, double& t, double dt, bool exponential, float rs, float as);
    void run(Voice& v, float* l, float* r, int n);
    Voice v_[kVoices];
    double sr_ = 48000;
    const std::vector<Zone>* zones_ = nullptr;
    int64_t clock_ = 0;
    int seq_[128] = {0};
    bool pedal_ = false;
    float modWheel_ = 0, volume_ = 1, expression_ = 1, pan_ = 0, bend_ = 0;
    Rng rng_;
    float tmp_[2][64];
};

}  // namespace mq
