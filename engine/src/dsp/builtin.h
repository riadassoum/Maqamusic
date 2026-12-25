// Common ground of the built-in instruments and effects: parameters with
// spoken text, sample-accurate events and state saved as JSON.
#pragma once
#include <atomic>
#include <functional>
#include <string>
#include <vector>
#include "core/util.h"
#include "host/plugin.h"

namespace mq {

struct ParamSpec {
    enum Kind { Linear, Log, Choice, Switch } kind;
    const char *id, *name, *group, *unit;
    double lo, hi, def;
    std::vector<const char*> choices;
    double toValue(double n) const;       // normalised -> real
    double toNorm(double v) const;
    std::string text(double n) const;
    bool parse(const std::string& s, double& n) const;
};
using PresetValues = std::vector<std::pair<const char*, double>>;  // real values by parameter id
struct PresetSpec { const char* name; PresetValues values; };

class Builtin : public IPlugin {
public:
    const PluginDesc& desc() const override { return desc_; }
    bool prepare(double sampleRate, int maxFrames, std::string& err) override;
    void release() override {}
    void process(const ProcessData&) noexcept override;
    void reset() override { clear(); }
    int latency() const override { return 0; }
    double tailSeconds() const override { return 0; }
    std::vector<ParamInfo> params() override;
    double getParam(uint32_t i) override { return i < spec_.size() ? value_[i].load(std::memory_order_relaxed) : 0; }
    void setParam(uint32_t i, double v) override;
    std::string paramText(uint32_t i, double v) override { return i < spec_.size() ? spec_[i].text(v) : ""; }
    bool textToParam(uint32_t i, const std::string& s, double& v) override { return i < spec_.size() && spec_[i].parse(s, v); }
    std::vector<std::string> presets() override;
    int currentPreset() override { return preset_; }
    bool loadPreset(int i) override;
    bool saveState(std::vector<uint8_t>&) override;
    bool loadState(const uint8_t*, size_t) override;
    bool hasEditor() override { return false; }
    bool openEditor(const std::string&) override { return false; }
    void closeEditor() override {}
    bool alive() const override { return true; }
    std::string microtuning() const override { return desc_.instrument ? "per-note" : "none"; }
    std::vector<std::string> tuningRoutes() override { return desc_.instrument ? std::vector<std::string>{"expression"} : std::vector<std::string>{}; }
    std::string tuning() const override { return desc_.instrument ? "expression" : "none"; }
    bool tuningVerified() const override { return desc_.instrument; }  // measured by our own tests

    // Main thread, after parameters were set by hand rather than by automation:
    // the place to load what a new setting needs.
    virtual void settled() {}

    // Dynamics: reductionDb() means something.
    virtual bool reducesGain() const { return false; }

    // A sample or SoundFont file, for the instruments that use one.
    virtual bool takesFile() const { return false; }
    virtual bool setFile(const std::string&, std::string& err) { err = "This built-in does not use a file."; return false; }
    virtual std::string file() const { return ""; }

protected:
    Builtin(const char* uid, const char* name, const char* category, bool instrument, std::vector<ParamSpec> spec, std::vector<PresetSpec> presets = {});
    // All of these run on the audio thread. render() gets stretches between
    // events; for effects `in` is the signal, side is null without a side chain.
    virtual void render(const float* const* in, const float* const* side, float* const* out, int n) = 0;
    virtual void note(const NoteEvent&) {}
    virtual void cc(int, float) {}
    virtual void clear() {}
    virtual void setup() {}                // main thread, after sample rate changes; may allocate
    // Real value of a parameter as it is now.
    float val(int i) const { return cur_[(size_t)i]; }
    // Called on the audio thread when any value differs from the last call.
    virtual void changed() {}
    int choice(int i) const { return (int)(cur_[(size_t)i] + 0.5f); }

    const TransportInfo* ti_ = nullptr;    // valid inside render()
    double sr_ = 48000;
    int maxFrames_ = 1024;
    int preset_ = 0;
    std::vector<ParamSpec> spec_;
    std::vector<PresetSpec> presetSpec_;
    PluginDesc desc_;

private:
    void refresh();
    std::unique_ptr<std::atomic<double>[]> value_;
    std::atomic<bool> dirty_{true};
    std::vector<float> cur_;
};

std::vector<PluginDesc> builtinList();
std::string spokenNumber(double v);        // short, no needless zeros

}  // namespace mq
