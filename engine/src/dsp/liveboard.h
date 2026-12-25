// The live keyboard's own sounds, played here instead of in Python.
//
// NVDA's add-on makes its notes in Python: which sample, which pitch, which
// level. What it cannot do in Python is deliver them quickly; a garbage
// collection or a busy screen reader delays it, and only a long queue hides
// that. So the finished recipe of each voice comes here and is rendered in the
// sound card's own callback. Every formula below is the one in mixer.py and
// sfengine.py, at their 44100 Hz, so moving a note over does not change it.
#pragma once
#include <cstdint>
#include <memory>
#include "json.hpp"

namespace mq {

class LiveBoard {
public:
    using json = nlohmann::json;
    LiveBoard();
    ~LiveBoard();
    // True for what may be done at once on the reading thread; the rest loads
    // files and belongs to the main thread.
    static bool quick(const json& p);
    // Any thread but the audio thread. Throws std::runtime_error with a sentence.
    json command(const json& p, int64_t arrivedNs);
    void prepare(double rate);                       // while no callback runs
    void mix(float* l, float* r, int n) noexcept;    // audio thread: adds to l and r
    void idle();                                     // frees what the audio thread is done with
    json status();
    struct Impl;
private:
    std::unique_ptr<Impl> p_;
};

}  // namespace mq
