#pragma once
#include <memory>
#include "builtin.h"
namespace mq {
std::unique_ptr<Builtin> makeSoundFont();
std::unique_ptr<Builtin> makeSampler();
std::unique_ptr<Builtin> makeAnalog();
std::unique_ptr<Builtin> makePluck();
std::unique_ptr<Builtin> makePercussion();
std::unique_ptr<Builtin> makeEq();
std::unique_ptr<Builtin> makeCompressor();
std::unique_ptr<Builtin> makeGate();
std::unique_ptr<Builtin> makeLimiter();
std::unique_ptr<Builtin> makeReverb();
std::unique_ptr<Builtin> makeDelay();
std::unique_ptr<Builtin> makeChorus();
std::unique_ptr<Builtin> makeFlanger();
std::unique_ptr<Builtin> makePhaser();
std::unique_ptr<Builtin> makeSaturator();
std::unique_ptr<Builtin> makeStereo();
std::unique_ptr<Builtin> makePitchShift();
std::unique_ptr<Builtin> makeTuner();
}
