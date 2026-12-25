// Plays one audio file across the keyboard, or an SFZ instrument (the common
// opcodes of the format, not all of it).
#include <cstring>
#include <map>
#include "io/audiofile.h"
#include "registry.h"
#include "voice.h"
namespace mq {
namespace {

struct Pcm { std::vector<float> l, r; double rate = 48000; int64_t frames = 0; };
using Ops = std::map<std::string, std::string>;

int keyNumber(const std::string& s) {
    if (s.empty()) return -1;
    if (isdigit((unsigned char)s[0]) || s[0] == '-') return atoi(s.c_str());
    static const int base[7] = {9, 11, 0, 2, 4, 5, 7};
    int c = tolower((unsigned char)s[0]);
    if (c < 'a' || c > 'g') return -1;
    int k = base[c - 'a'];
    size_t i = 1;
    if (i < s.size() && s[i] == '#') { ++k; ++i; } else if (i < s.size() && s[i] == 'b') { --k; ++i; }
    return k + (atoi(s.c_str() + i) + 1) * 12;
}

class Sampler : public Builtin {
    enum P { Root, Fine, Att, Rel, Cut, Loop, Vel, Vib, VibHz, Vol };
public:
    Sampler() : Builtin("sampler", "Sampler", "Instrument", true, {
        {ParamSpec::Linear, "root", "Original key", "", "", 0, 127, 60, {}},
        {ParamSpec::Linear, "fine", "Fine tuning", "", "cents", -100, 100, 0, {}},
        {ParamSpec::Log, "attack", "Attack", "Envelope", "ms", 0.1, 5000, 1, {}},
        {ParamSpec::Log, "release", "Release", "Envelope", "ms", 5, 10000, 300, {}},
        {ParamSpec::Log, "cutoff", "Filter cutoff", "Tone", "Hz", 50, 20000, 20000, {}},
        {ParamSpec::Choice, "loop", "Play", "", "", 0, 3, 0, {"Once", "Loop", "Loop until released", "Whole file"}},
        {ParamSpec::Linear, "velocity", "Velocity response", "", "%", 0, 100, 100, {}},
        {ParamSpec::Linear, "vibrato", "Vibrato depth", "Vibrato", "cents", 0, 100, 0, {}},
        {ParamSpec::Linear, "vibratoRate", "Vibrato speed", "Vibrato", "Hz", 0.5, 12, 5.5, {}},
        {ParamSpec::Linear, "volume", "Volume", "", "dB", -60, 12, 0, {}},
    }) {}
    bool takesFile() const override { return true; }
    std::string file() const override { return path_; }
    double tailSeconds() const override { return 10; }
    bool setFile(const std::string& p, std::string& err) override {
        std::vector<Zone> z;
        std::string low = p;
        for (auto& c : low) c = (char)tolower((unsigned char)c);
        bool sfz = low.size() > 4 && low.compare(low.size() - 4, 4, ".sfz") == 0;
        if (!(sfz ? readSfz(p, z, err) : readOne(p, z, err))) return false;
        synth_.kill();
        zones_ = std::move(z);
        sfz_ = sfz;
        path_ = p;
        synth_.setZones(&zones_);
        apply();
        return true;
    }
protected:
    void setup() override { synth_.prepare(sr_); synth_.setZones(&zones_); level_.setTime(sr_, 20); level_.snap((float)dbToGain(val(Vol))); }
    void clear() override { synth_.kill(); }
    void changed() override { apply(); level_.set((float)dbToGain(val(Vol))); }
    void note(const NoteEvent& e) override { synth_.note(e); }
    void cc(int n, float v) override { synth_.cc(n, v); }
    void render(const float* const*, const float* const*, float* const* out, int n) override {
        synth_.render(out, n);
        for (int i = 0; i < n; ++i) { float g = level_.next(); out[0][i] *= g; out[1][i] *= g; }
    }
    // Parameters shape the zones in place; for an SFZ only the global ones do.
    void apply() {
        synth_.vibrato = val(Vib);
        synth_.vibratoRate = val(VibHz);
        synth_.cutoffShift = 0;
        if (sfz_) { synth_.releaseScale = val(Rel) / 300; synth_.attackScale = 1; return; }
        synth_.releaseScale = 1;
        for (auto& z : zones_) {
            z.root = std::round(val(Root)); z.tune = val(Fine);
            // The envelope falls 100 dB in its time; 60 dB is what one hears.
            z.amp.attack = val(Att) / 1000; z.amp.release = val(Rel) / 1000 * 1.67f;
            z.cutoff = val(Cut) > 19000 ? 0 : val(Cut);
            static const Zone::Loop l[4] = {Zone::None, Zone::Forever, Zone::UntilRelease, Zone::OneShot};
            z.loop = l[choice(Loop)];
            z.velTrack = val(Vel) / 100;
        }
    }
private:
    std::shared_ptr<Pcm> load(const std::string& p, std::string& err) {
        auto d = std::make_shared<Pcm>();
        std::vector<float> x;
        int ch = 0;
        if (!loadAudio(p, x, ch, d->rate, err, (int64_t)200000000)) return nullptr;
        d->frames = (int64_t)(x.size() / (size_t)ch);
        if (d->frames < 2) { err = "The sample is empty: " + p; return nullptr; }
        d->l.resize((size_t)d->frames);
        if (ch == 2) d->r.resize((size_t)d->frames);
        for (size_t i = 0; i < (size_t)d->frames; ++i) { d->l[i] = x[i * (size_t)ch]; if (ch == 2) d->r[i] = x[i * 2 + 1]; }
        return d;
    }
    static void wave(Zone& z, const std::shared_ptr<Pcm>& d) {
        z.keep = d; z.data = d->l.data(); z.dataR = d->r.empty() ? nullptr : d->r.data(); z.rate = d->rate;
        z.start = 0; z.end = (uint32_t)d->frames; z.loopStart = 0; z.loopEnd = z.end;
    }
    bool readOne(const std::string& p, std::vector<Zone>& z, std::string& err) {
        auto d = load(p, err);
        if (!d) return false;
        Zone q;
        wave(q, d);
        z.push_back(q);
        return true;
    }
    bool readSfz(const std::string& p, std::vector<Zone>& out, std::string& err) {
        FILE* f = openUtf8(p, "rb");
        if (!f) { err = "The SFZ file could not be opened: " + p; return false; }
        std::string text;
        char b[65536];
        size_t n;
        while ((n = fread(b, 1, sizeof b, f)) > 0 && text.size() < 50000000) text.append(b, n);
        fclose(f);
        std::string dir = p.substr(0, p.find_last_of("/\\") + 1), base;
        Ops control, global, master, group, region;
        std::map<std::string, std::shared_ptr<Pcm>> cache;
        Ops* now = nullptr;
        bool inRegion = false;
        std::string firstErr;
        int64_t bytes = 0;
        auto flush = [&] {
            if (!inRegion) return;
            inRegion = false;
            Ops o = global;
            for (auto* m : {&master, &group, &region}) for (auto& kv : *m) o[kv.first] = kv.second;
            region.clear();
            auto it = o.find("sample");
            if (it == o.end() || it->second.empty() || it->second[0] == '*') return;
            if (o.count("trigger") && o["trigger"] != "attack") return;   // release and legato layers are not supported
            std::string path = dir + (control.count("default_path") ? control["default_path"] : "") + it->second;
            for (auto& c : path) if (c == '\\') c = '/';
            auto& d = cache[path];
            if (!d) {
                if (bytes > 1500000000) { err = "The instrument is too big for the memory."; return; }
                std::string e;
                d = load(path, e);
                if (!d) { if (firstErr.empty()) firstErr = e; return; }
                bytes += d->frames * 4 * (d->r.empty() ? 1 : 2);
            }
            auto num = [&](const char* k, double def) { auto i = o.find(k); return i == o.end() ? def : strtod(i->second.c_str(), nullptr); };
            auto key = [&](const char* k, int def) { auto i = o.find(k); int v = i == o.end() ? -1 : keyNumber(i->second); return v < 0 ? def : v; };
            Zone z;
            wave(z, d);
            int one = key("key", -1);
            z.loKey = key("lokey", one >= 0 ? one : 0);
            z.hiKey = key("hikey", one >= 0 ? one : 127);
            z.root = key("pitch_keycenter", one >= 0 ? one : 60);
            z.loVel = num("lovel", 0) <= 1 ? 0 : (float)((num("lovel", 0) - 0.5) / 127);
            z.hiVel = num("hivel", 127) >= 127 ? 1 : (float)((num("hivel", 127) + 0.5) / 127);
            z.track = num("pitch_keytrack", 100);
            z.tune = (num("transpose", 0) * 100 + num("tune", num("pitch", 0)) + num("octave_offset", 0) * 1200);
            z.gain = (float)dbToGain(num("volume", 0)) * (float)(num("amplitude", 100) / 100);
            z.pan = (float)(num("pan", 0) / 100);
            z.velTrack = (float)clamp(num("amp_veltrack", 100) / 100, 0.0, 1.0);
            z.start = (uint32_t)clamp(num("offset", 0), 0.0, (double)d->frames - 2);
            if (o.count("end")) z.end = (uint32_t)clamp(num("end", 0) + 1, (double)z.start + 2, (double)d->frames);
            if (o.count("loop_start")) z.loopStart = (uint32_t)clamp(num("loop_start", 0), 0.0, (double)d->frames - 2);
            if (o.count("loopstart")) z.loopStart = (uint32_t)clamp(num("loopstart", 0), 0.0, (double)d->frames - 2);
            if (o.count("loop_end")) z.loopEnd = (uint32_t)clamp(num("loop_end", 0) + 1, 2.0, (double)d->frames);
            if (o.count("loopend")) z.loopEnd = (uint32_t)clamp(num("loopend", 0) + 1, 2.0, (double)d->frames);
            std::string lm = o.count("loop_mode") ? o["loop_mode"] : o.count("loopmode") ? o["loopmode"] : "";
            z.loop = lm == "loop_continuous" ? Zone::Forever : lm == "loop_sustain" ? Zone::UntilRelease : lm == "one_shot" ? Zone::OneShot : Zone::None;
            z.amp.delay = (float)num("ampeg_delay", 0); z.amp.attack = (float)num("ampeg_attack", 0); z.amp.hold = (float)num("ampeg_hold", 0);
            z.amp.decay = (float)num("ampeg_decay", 0) * 1.67f; z.amp.sustain = (float)clamp(num("ampeg_sustain", 100) / 100, 0.0, 1.0);
            z.amp.release = (float)std::max(0.005, num("ampeg_release", 0.02)) * 1.67f;
            if (o.count("cutoff") && (!o.count("fil_type") || o["fil_type"].compare(0, 3, "lpf") == 0)) { z.cutoff = (float)num("cutoff", 0); z.resonance = (float)num("resonance", 0); }
            z.mod.attack = (float)num("fileg_attack", 0); z.mod.hold = (float)num("fileg_hold", 0); z.mod.decay = (float)num("fileg_decay", 0);
            z.mod.sustain = (float)clamp(num("fileg_sustain", 100) / 100, 0.0, 1.0); z.mod.release = (float)num("fileg_release", 0.02); z.modToCutoff = (float)num("fileg_depth", 0);
            z.group = (int)num("group", 0); z.offBy = (int)num("off_by", num("offby", 0));
            z.seqLength = std::max(1, (int)num("seq_length", 1)); z.seqPos = std::max(1, (int)num("seq_position", 1));
            z.loRand = (float)num("lorand", 0); z.hiRand = (float)num("hirand", 1);
            out.push_back(z);
        };
        size_t i = 0;
        auto space = [&](size_t k) { return k >= text.size() || text[k] == '\n' || text[k] == '\r'; };
        while (i < text.size()) {
            char c = text[i];
            if (isspace((unsigned char)c)) { ++i; continue; }
            if (c == '/' && i + 1 < text.size() && text[i + 1] == '/') { while (!space(i)) ++i; continue; }
            if (c == '/' && i + 1 < text.size() && text[i + 1] == '*') { size_t e = text.find("*/", i + 2); i = e == std::string::npos ? text.size() : e + 2; continue; }
            if (c == '#') { while (!space(i)) ++i; continue; }          // #include and #define are not supported
            if (c == '<') {
                size_t e = text.find('>', i);
                if (e == std::string::npos) break;
                std::string h = text.substr(i + 1, e - i - 1);
                flush();
                if (h == "region") { inRegion = true; now = &region; }
                else if (h == "group") { group.clear(); now = &group; }
                else if (h == "master") { master.clear(); group.clear(); now = &master; }
                else if (h == "global") { global.clear(); master.clear(); group.clear(); now = &global; }
                else if (h == "control") now = &control;
                else now = nullptr;
                i = e + 1;
                continue;
            }
            size_t eq = i;
            while (eq < text.size() && text[eq] != '=' && !isspace((unsigned char)text[eq])) ++eq;
            if (eq >= text.size() || text[eq] != '=') { i = eq; continue; }
            std::string name = text.substr(i, eq - i);
            size_t v = eq + 1, e = v;
            if (name == "sample" || name == "default_path") {
                // File names may hold spaces: the value runs to the end of the line
                // or to the next word followed by an equals sign.
                size_t line = v;
                while (!space(line)) ++line;
                e = line;
                for (size_t q = v; q < line; ++q)
                    if (text[q] == '=' ) { size_t w = q; while (w > v && !isspace((unsigned char)text[w - 1])) --w; if (w > v) { e = w; break; } }
                size_t cm = text.find("//", v);
                if (cm != std::string::npos && cm < e && cm > v && isspace((unsigned char)text[cm - 1])) e = cm;
                size_t t = text.find('<', v);
                if (t != std::string::npos && t < e) e = t;
            } else {
                while (e < text.size() && !isspace((unsigned char)text[e]) && text[e] != '<') ++e;
            }
            std::string val = text.substr(v, e - v);
            while (!val.empty() && isspace((unsigned char)val.back())) val.pop_back();
            if (now) (*now)[name] = val;
            i = std::max(e, eq + 1);
        }
        flush();
        if (out.empty() && err.empty()) err = !firstErr.empty() ? firstErr : "The SFZ file has no region that can be played: " + p;
        return !out.empty();
    }
    std::vector<Zone> zones_;
    std::string path_;
    bool sfz_ = false;
    ZoneSynth synth_;
    Ramp level_;
};
}  // namespace
std::unique_ptr<Builtin> makeSampler() { return std::make_unique<Sampler>(); }
}  // namespace mq
