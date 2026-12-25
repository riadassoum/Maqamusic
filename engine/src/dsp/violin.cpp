#include "violin.h"
#include <mutex>
#include "json.hpp"
#include "io/audiofile.h"
#include "voice.h"

namespace mq {

static bool readData(const std::string& dir, ViolinData& d, std::string& err) {
    FILE* f = openUtf8(dir + "violin.json", "rb");
    if (!f) { err = "The recordings of the violin are missing."; return false; }
    std::string text;
    char b[65536];
    size_t n;
    while ((n = fread(b, 1, sizeof b, f)) > 0) text.append(b, n);
    fclose(f);
    int ch = 0;
    auto j = nlohmann::json::parse(text, nullptr, false);
    if (!j.is_object() || !j.contains("zones") || !loadAudio(dir + "violin.flac", d.pcm, ch, d.rate, err, 60000000)) { if (err.empty()) err = "The recordings of the violin are damaged."; return false; }
    try {
        d.hop = j.at("hop");
        for (auto& q : j.at("zones")) {
            ViolinData::Zone z;
            z.key = q.at("key"); z.soft = q.at("soft"); z.start = q.at("start"); z.frames = q.at("frames");
            z.loopA = q.at("loop").at(0); z.loopB = q.at("loop").at(1); z.tune = q.at("tune"); z.depth = q.at("depth");
            for (auto& c : q.at("curve")) z.curve.push_back(c.get<float>() / 10);
            if (ch != 1 || d.hop < 1 || (size_t)z.start + z.frames > d.pcm.size() || z.loopA < 8 || z.loopB + 8 > z.frames || z.loopA + 1000 > z.loopB || z.curve.size() < z.loopB / (size_t)d.hop + 2) throw std::runtime_error("range");
            d.zones.push_back(std::move(z));
        }
        if (d.zones.empty()) throw std::runtime_error("empty");
    } catch (const std::exception&) { err = "The recordings of the violin are damaged."; return false; }
    return true;
}

const ViolinData* ViolinData::get(std::string& err) {
    static std::mutex m;
    static std::unique_ptr<ViolinData> kept;
    std::lock_guard<std::mutex> g(m);
    if (kept) return kept.get();
    // Next to the program; a developer's build finds the one in the add-on.
    std::string here = programDirUtf8();
    for (std::string dir : {here + "/violin/", here + "/../../globalPlugins/maqamKeyboard/engine/violin/"}) {
        auto d = std::make_unique<ViolinData>();
        err.clear();
        if (readData(dir, *d, err)) { kept = std::move(d); return kept.get(); }
    }
    return nullptr;
}

void BowedViolin::prepare(double sr) { sr_ = sr; sincRow(0); }
void BowedViolin::clear() { for (auto& v : v_) v.z = nullptr; pedal_ = false; last_ = -1; now_ = 0; }
void BowedViolin::pedal(bool down) {
    pedal_ = down;
    if (!down) for (auto& v : v_) if (v.z && v.held) letGo(v);
}

void BowedViolin::note(const ViolinData& d, const NoteEvent& e, const Settings& s) {
    if (e.type != NoteEvent::On) {
        for (auto& v : v_) {
            if (!v.z || v.id != e.voiceId) continue;
            if (e.type == NoteEvent::Off && v.on) { if (pedal_) { v.on = false; v.held = true; } else letGo(v); }
            else if (e.type == NoteEvent::Choke) v.choke = true;
            else if (e.type == NoteEvent::Tune) v.target = e.key * 100 + e.cents;
        }
        return;
    }
    double want = e.key * 100 + e.cents;
    // A note that begins while the bow is still on the one before is bowed over:
    // no new attack, and the finger slides. Notes struck together are a chord.
    Voice* from = last_ >= 0 && v_[last_].z ? &v_[last_] : nullptr;
    if (from) {
        bool ringing = from->on || from->held;
        double since = (double)(now_ - (ringing ? from->born : from->offAt)) / sr_, apart = std::fabs(from->target - want);
        if (s.glide <= 0 || from->choke || apart > 1250 || (ringing ? since < 0.05 : since > 0.06)) from = nullptr;
    }
    Voice* b = nullptr;
    for (auto& v : v_) if (!v.z) { b = &v; break; }
    if (!b) { double q = 1e30; for (auto& v : v_) { if (&v == from) continue; double w = (v.on || v.held ? 1e3 : 0) + v.env * v.gain + (double)v.born * 1e-12; if (w < q) { q = w; b = &v; } } }
    double cur = from ? from->cur : want;
    if (from && !from->on && !from->held) from->rel = 0.035f;   // the bow has moved on
    float vel = clamp(e.velocity, 0.0f, 1.0f);
    const ViolinData::Zone* z = nullptr;
    for (auto& q : d.zones) if (q.soft == (vel < 0.45f) && (!z || std::fabs(q.key * 100 - want) < std::fabs(z->key * 100 - want))) z = &q;
    if (!z) z = &d.zones[0];
    Voice& v = *b;
    v = Voice{};
    v.z = z;
    v.id = e.voiceId; v.on = true; v.born = now_;
    v.cur = cur; v.target = want;
    v.vel = vel;
    v.gain = (float)dbToGain(24 * (std::sqrt(vel) - 0.9));      // about 12 dB from quiet to loud
    v.slur = from != nullptr;
    v.fadeIn = v.slur ? 0.03f : std::max(0.0005f, s.attack);
    // The same note again must not be the same bow stroke again.
    static const double turns[4] = {0, 0.007, 0.003, 0.011};
    double off = v.slur ? 0.3 : 0;
    v.pos = (off + turns[turn_++ & 3]) * d.rate;
    last_ = (int)(b - v_);
}

void BowedViolin::control(const ViolinData& d, Voice& v, int n, const Settings& s, double bend, float wheel) {
    const auto& z = *v.z;
    double dt = n / sr_;
    v.t += dt;
    v.cur += (v.target - v.cur) * (1 - std::exp(-dt / std::max(0.002, s.glide / 3.0)));
    if (std::fabs(v.target - v.cur) < 0.02) v.cur = v.target;
    double x = v.pos / d.hop;
    size_t i = std::min((size_t)x, z.curve.size() - 2);
    double c = z.curve[i] + (z.curve[i + 1] - z.curve[i]) * std::min(1.0, x - (double)i);
    // Recorded vibrato, scaled to the depth asked for; an open string has none to scale.
    double depth = s.vibrato * std::min(1.0, std::max(0.0, (v.t - s.vibratoDelay) / 0.25 + (s.vibratoDelay <= 0)));
    double k = z.depth > 4 ? std::min(2.5, depth / z.depth) : 0;
    double shake = c * (k - 1);
    if (wheel > 0) {
        v.vibPh += 2 * kPi * 5.6 * dt;
        if (v.vibPh > 2 * kPi) v.vibPh -= 2 * kPi;
        shake += wheel * 45 * std::sin(v.vibPh);
    }
    v.step = d.rate / sr_ * std::exp2((v.cur + bend + shake - z.key * 100 - z.tune) / 1200);
    if (v.on || v.held) v.env = std::min(1.0f, v.env + (float)(dt / v.fadeIn));
    else v.env *= (float)std::exp(-4.6 * dt / (v.rel > 0 ? v.rel : s.release));
    // Vibrato moves the overtones through the body's resonances: it is heard
    // in colour and strength, not in pitch alone.
    double sway = wheel > 0 ? wheel * std::sin(v.vibPh) : 0;
    double hz = s.cutoff * std::exp2(1.6 * (v.vel - 1) + 0.25 * sway);
    v.f.set(Svf::LowPass, clamp(hz, 200.0, sr_ * 0.45), 0.6, 0, sr_);
    v.tone = v.choke ? 0 : v.env * v.gain * (float)(1 + 0.12 * sway);
}

void BowedViolin::render(const ViolinData& d, float* const* out, int n, const Settings& s, double bend, float wheel) {
    for (int at = 0; at < n;) {
        int m = std::min(16, n - at);
        for (auto& v : v_) {
            if (!v.z) continue;
            const auto& z = *v.z;
            control(d, v, m, s, bend, wheel);
            const float* p = d.pcm.data() + z.start;
            float dg = (v.tone - v.g) / (float)m;
            double len = z.loopB - z.loopA;
            for (int i = 0; i < m; ++i) {
                if (v.pos >= z.loopB) v.pos -= len;
                int64_t ip = (int64_t)v.pos;
                const float* w = sincRow(v.pos - (double)ip);
                float y = 0;
                if (ip >= 3) for (int k = 0; k < 8; ++k) y += w[k] * p[ip - 3 + k];
                else for (int k = 0; k < 8; ++k) y += ip - 3 + k >= 0 ? w[k] * p[ip - 3 + k] : 0;
                v.pos += v.step;
                v.g += dg;
                y = (float)v.f.run(y) * v.g;
                out[0][at + i] += y;
                out[1][at + i] += y;
            }
            if (v.choke || (!v.on && !v.held && v.env < 1e-5f)) v.z = nullptr;
        }
        at += m;
        now_ += m;
    }
}

}  // namespace mq
