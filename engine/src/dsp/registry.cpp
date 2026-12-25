#include "registry.h"
namespace mq {
namespace {
struct Entry { const char* uid; std::unique_ptr<Builtin> (*make)(); };
const Entry kAll[] = {
    {"soundfont", makeSoundFont}, {"sampler", makeSampler}, {"analog", makeAnalog}, {"pluck", makePluck}, {"percussion", makePercussion},
    {"eq", makeEq}, {"compressor", makeCompressor}, {"gate", makeGate}, {"limiter", makeLimiter}, {"reverb", makeReverb}, {"delay", makeDelay},
    {"chorus", makeChorus}, {"flanger", makeFlanger}, {"phaser", makePhaser}, {"saturator", makeSaturator}, {"stereo", makeStereo},
    {"pitchshift", makePitchShift}, {"tuner", makeTuner},
};
}  // namespace
std::unique_ptr<IPlugin> createBuiltin(const std::string& uid, std::string& err) {
    for (auto& e : kAll) if (uid == e.uid) return e.make();
    err = "There is no built-in called " + uid + ".";
    return nullptr;
}
std::vector<PluginDesc> builtinList() {
    std::vector<PluginDesc> v;
    for (auto& e : kAll) v.push_back(e.make()->desc());
    return v;
}
}  // namespace mq
