// SoundFont 2 player: the file is read by TinySoundFont, the sound is made by
// our own voices so that every note can have its own exact pitch.
#include <cstring>
#include <map>
#include <mutex>
#include "io/audiofile.h"
#include "registry.h"
#include "voice.h"
#define TSF_IMPLEMENTATION
#define TSF_STATIC
#define TSF_NO_STDIO
#if defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#endif
#include "tsf.h"
#if defined(__GNUC__)
#pragma GCC diagnostic pop
#endif

namespace mq {
namespace {

struct Font {
    tsf* f = nullptr;
    ~Font() { if (f) tsf_close(f); }
};
// Several tracks usually share one SoundFont; its samples are loaded once.
std::shared_ptr<Font> loadFont(const std::string& path, std::string& err) {
    static std::mutex m;
    static std::map<std::string, std::weak_ptr<Font>> cache;
    std::lock_guard<std::mutex> g(m);
    std::string key = path + "|" + std::to_string(fileSizeUtf8(path));
    if (auto s = cache[key].lock()) return s;
    cache.erase(key);
    FILE* fp = openUtf8(path, "rb");
    if (!fp) { err = "The SoundFont could not be opened: " + path; return nullptr; }
    char head[12] = {0};
    bool sf2 = fread(head, 1, 12, fp) == 12 && !memcmp(head, "RIFF", 4) && !memcmp(head + 8, "sfbk", 4);
    fseek(fp, 0, SEEK_SET);
    auto s = std::make_shared<Font>();
    if (sf2) {
        tsf_stream st;
        st.data = fp;
        st.read = [](void* d, void* p, unsigned n) { return (int)fread(p, 1, n, (FILE*)d); };
        st.skip = [](void* d, unsigned n) { return (int)(fseek((FILE*)d, (long)n, SEEK_CUR) == 0); };
        s->f = tsf_load(&st);
    }
    fclose(fp);
    if (!s->f) { err = "This is not a SoundFont 2 file that can be played: " + path; return nullptr; }
    cache[key] = s;
    return s;
}

std::vector<std::string> defaultFonts() {
    std::vector<std::string> v;
    if (const char* e = getenv("MAQAMUSIC_SOUNDFONT")) v.push_back(e);
    std::string d = programDirUtf8();
    v.push_back(d + "/../soundfonts/maqam_gm.sf2");
    v.push_back(d + "/../../globalPlugins/maqamKeyboard/soundfonts/maqam_gm.sf2");  // a build directory
    return v;
}

class SoundFont : public Builtin {
public:
    SoundFont() : Builtin("soundfont", "SoundFont player", "Instrument", true, {
        {ParamSpec::Linear, "volume", "Volume", "", "dB", -60, 12, 0, {}},
        {ParamSpec::Log, "attack", "Attack time", "Envelope", "times", 0.1, 10, 1, {}},
        {ParamSpec::Log, "release", "Release time", "Envelope", "times", 0.1, 10, 1, {}},
        {ParamSpec::Linear, "brightness", "Brightness", "Tone", "%", -100, 100, 0, {}},
        {ParamSpec::Linear, "vibrato", "Vibrato depth", "Vibrato", "cents", 0, 100, 0, {}},
        {ParamSpec::Linear, "vibratoRate", "Vibrato speed", "Vibrato", "Hz", 0.5, 12, 5.5, {}},
        {ParamSpec::Linear, "velocity", "Velocity response", "", "%", 0, 200, 100, {}},
    }) {}
    bool takesFile() const override { return true; }
    std::string file() const override { return path_; }
    bool setFile(const std::string& p, std::string& err) override {
        auto f = loadFont(p, err);
        if (!f) return false;
        font_ = f;
        path_ = p;
        names_.clear();
        order_.clear();
        synth_.kill();
        made_.clear();
        for (int i = 0; i < f->f->presetNum; ++i) order_.push_back(i);
        std::stable_sort(order_.begin(), order_.end(), [&](int a, int b) {
            auto &x = f->f->presets[a], &y = f->f->presets[b];
            return x.bank != y.bank ? x.bank < y.bank : x.preset < y.preset;
        });
        for (int i : order_) {
            std::string n(f->f->presets[i].presetName, strnlen(f->f->presets[i].presetName, 20));
            for (auto& c : n) if ((unsigned char)c < 32 || (unsigned char)c > 126) c = ' ';
            names_.push_back(n + ", bank " + std::to_string(f->f->presets[i].bank) + ", program " + std::to_string(f->f->presets[i].preset));
        }
        preset_ = 0;
        use(0);
        return true;
    }
    std::vector<std::string> presets() override { return names_; }
    bool loadPreset(int i) override {
        if (i < 0 || (size_t)i >= order_.size()) return false;
        preset_ = i;
        use(i);
        return true;
    }
    double tailSeconds() const override { return 5; }
    bool prepare(double sr, int n, std::string& err) override {
        // Without a file of its own it plays the add-on's General MIDI set.
        if (!font_) { std::string e; for (auto& p : defaultFonts()) if (setFile(p, e)) { path_.clear(); break; } }
        return Builtin::prepare(sr, n, err);
    }

protected:
    void setup() override { synth_.prepare(sr_); level_.setTime(sr_, 20); level_.snap((float)dbToGain(val(0))); }
    void clear() override { synth_.kill(); }
    void note(const NoteEvent& e) override { swap(); synth_.note(e); }
    void cc(int n, float v) override { synth_.cc(n, v); }
    void changed() override {
        level_.set((float)dbToGain(val(0)));
        synth_.attackScale = val(1);
        synth_.releaseScale = val(2);
        synth_.cutoffShift = val(3) * 36;     // three octaves each way
        synth_.vibrato = val(4);
        synth_.vibratoRate = val(5);
        synth_.velCurve = std::max(0.01f, val(6) / 100);
    }
    void render(const float* const*, const float* const*, float* const* out, int n) override {
        swap();
        synth_.render(out, n);
        for (int i = 0; i < n; ++i) { float g = level_.next(); out[0][i] *= g; out[1][i] *= g; }
    }

private:
    using Zones = std::shared_ptr<const std::vector<Zone>>;
    // The audio thread takes a preset over by pointer, so none is freed before
    // the file changes (which only happens while the audio is suspended).
    void use(int i) {
        if (auto old = made_[i]) { next_.store(old.get(), std::memory_order_release); return; }
        auto z = std::make_shared<std::vector<Zone>>();
        const tsf* f = font_->f;
        const tsf_preset& p = f->presets[order_[(size_t)i]];
        for (int k = 0; k < p.regionNum; ++k) {
            const tsf_region& r = p.regions[k];
            if (r.end <= r.offset) continue;
            Zone q;
            q.keep = font_;
            q.data = f->fontSamples;
            q.rate = r.sample_rate ? r.sample_rate : 44100;
            q.start = r.offset; q.end = r.end;
            q.loopStart = r.loop_start; q.loopEnd = r.loop_end;
            q.loop = r.loop_mode == TSF_LOOPMODE_CONTINUOUS ? Zone::Forever : r.loop_mode == TSF_LOOPMODE_SUSTAIN ? Zone::UntilRelease : Zone::None;
            if (q.loopEnd <= q.loopStart || q.loopEnd > q.end + 1) q.loop = q.loopEnd > q.loopStart && q.loopEnd <= q.end + 8 ? q.loop : Zone::None;
            q.loKey = r.lokey; q.hiKey = r.hikey;
            q.loVel = r.lovel <= 1 ? 0 : (r.lovel - 0.5f) / 127; q.hiVel = r.hivel >= 127 ? 1 : (r.hivel + 0.5f) / 127;
            q.root = r.pitch_keycenter;
            q.track = r.pitch_keytrack;
            q.tune = (r.transpose * 100 + r.tune) * r.pitch_keytrack / 100.0;
            q.gain = (float)std::pow(10.0, -r.attenuation / 20);
            q.pan = r.pan * 2;
            auto env = [](const tsf_envelope& e) {
                Env o;
                o.delay = e.delay; o.attack = e.attack; o.sustain = e.sustain; o.release = e.release;
                o.hold = e.keynumToHold != 0 ? (float)std::pow(2.0, e.hold / 1200) : e.hold;
                o.decay = e.keynumToDecay != 0 ? (float)std::pow(2.0, e.decay / 1200) : e.decay;
                return o;
            };
            q.amp = env(r.ampenv);
            q.mod = env(r.modenv);
            q.cutoff = r.initialFilterFc < 13500 ? (float)(8.176 * std::pow(2.0, r.initialFilterFc / 1200.0)) : 0;
            q.resonance = r.initialFilterQ / 10.0f;
            q.modToPitch = (float)r.modEnvToPitch; q.modToCutoff = (float)r.modEnvToFilterFc;
            q.vibRate = (float)(8.176 * std::pow(2.0, r.freqVibLFO / 1200.0)); q.vibDelay = r.delayVibLFO; q.vibDepth = (float)r.vibLfoToPitch;
            q.lfoRate = (float)(8.176 * std::pow(2.0, r.freqModLFO / 1200.0)); q.lfoDelay = r.delayModLFO;
            q.lfoToPitch = (float)r.modLfoToPitch; q.lfoToCutoff = (float)r.modLfoToFilterFc; q.lfoToGain = r.modLfoToVolume / 10.0f;
            q.group = (int)r.group;
            z->push_back(q);
        }
        made_[i] = z;
        next_.store(z.get(), std::memory_order_release);
    }
    void swap() {
        const std::vector<Zone>* n = next_.exchange(nullptr, std::memory_order_acquire);
        if (n) synth_.setZones(n);
    }
    std::shared_ptr<Font> font_;
    std::string path_;
    std::vector<std::string> names_;
    std::vector<int> order_;
    std::map<int, Zones> made_;
    std::atomic<const std::vector<Zone>*> next_{nullptr};
    ZoneSynth synth_;
    Ramp level_;
};
}  // namespace

std::unique_ptr<Builtin> makeSoundFont() { return std::make_unique<SoundFont>(); }

}  // namespace mq
