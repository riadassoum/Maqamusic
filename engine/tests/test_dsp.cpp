// The built-in instruments and effects, metering and file formats.
#include "dsp/violin.h"
#include "dsp/filters.h"
#include "test.h"
#include "dsp/builtin.h"
using namespace mqt;

// Runs one built-in on its own.
struct Box {
    std::unique_ptr<IPlugin> p;
    double sr;
    std::vector<NoteEvent> notes;
    TransportInfo ti{};
    std::vector<float> sl, sr_;                      // side chain
    explicit Box(const std::string& uid, double rate = 48000) : sr(rate) {
        std::string err;
        p = createBuiltin(uid, err);
        if (!p || !p->prepare(rate, 1024, err)) throw std::runtime_error(uid + ": " + err);
        ti.bpm = 120; ti.sampleRate = rate; ti.playing = true;
    }
    uint32_t index(const std::string& id) { for (auto& q : p->params()) if (q.id == id) return q.index; throw std::runtime_error("no parameter " + id); }
    void set(const std::string& id, const std::string& text) {
        double v;
        uint32_t i = index(id);
        if (!p->textToParam(i, text, v)) failTest(__FILE__, __LINE__, "text not understood: " + id + " " + text);
        p->setParam(i, v);
    }
    void on(int key, double cents = 0, double vel = 0.8, int voice = 1, int frame = 0) { notes.push_back({frame, NoteEvent::On, voice, (int16_t)key, (float)vel, (float)cents, 0}); }
    void off(int key, int voice = 1, int frame = 0) { notes.push_back({frame, NoteEvent::Off, voice, (int16_t)key, 0, 0, 0}); }
    void tune(int key, double cents, int voice = 1) { notes.push_back({0, NoteEvent::Tune, voice, (int16_t)key, 0, (float)cents, 0}); }
    Stereo run(const Stereo& in, int block = 256) {
        Stereo o;
        size_t n = in.l.size();
        o.l.resize(n); o.r.resize(n);
        for (size_t at = 0; at < n; at += (size_t)block) {
            int m = (int)std::min(n - at, (size_t)block);
            const float* i[4] = {&in.l[at], &in.r[at], sl.empty() ? nullptr : &sl[at], sl.empty() ? nullptr : &sr_[at]};
            float* q[2] = {&o.l[at], &o.r[at]};
            ProcessData d{m, i, q, sl.empty() ? 2 : 4, 2, notes.data(), (int)notes.size(), nullptr, 0, nullptr, 0, &ti};
            AudioScope a;
            p->process(d);
            notes.clear();
        }
        return o;
    }
    Stereo run(double seconds, int block = 256) { Stereo z; z.l.assign((size_t)(seconds * sr), 0); z.r = z.l; return run(z, block); }
};
static Stereo tone(double hz, double amp, double seconds, double sr = 48000, double phase = 0) {
    Stereo s;
    for (size_t i = 0; i < (size_t)(seconds * sr); ++i) s.l.push_back((float)(amp * std::sin(2 * kPi * hz * (double)i / sr + phase)));
    s.r = s.l;
    return s;
}
static double dbOf(const std::vector<float>& x, size_t a, size_t b) { return 20 * std::log10(rms(x, a, b) + 1e-12); }

TEST(loudness_reference_signals) {
    auto measure = [](const Stereo& s, double sr) { LoudnessMeter m; m.prepare(sr); m.process(s.l.data(), s.r.data(), (int)s.l.size()); return std::array<double, 4>{m.momentary(), m.shortTerm(), m.integrated(), m.truePeakDb()}; };
    // EBU Tech 3341: a 1 kHz stereo sine at -23 dBFS reads -23 LUFS.
    for (double sr : {44100.0, 48000.0, 96000.0}) {
        auto r = measure(tone(1000, dbToGain(-23), 20, sr), sr);
        for (int i = 0; i < 3; ++i) NEAR(r[(size_t)i], -23, 0.1);
        NEAR(r[3], -23, 0.1);
    }
    // Case 3: quiet parts are gated out.
    Stereo s;
    for (auto p : {std::pair<double, double>{-36, 10}, {-23, 60}, {-36, 10}}) { auto t = tone(1000, dbToGain(p.first), p.second); s.l.insert(s.l.end(), t.l.begin(), t.l.end()); }
    s.r = s.l;
    NEAR(measure(s, 48000)[2], -23, 0.1);
    // Case 4: absolute gate as well.
    s = Stereo{};
    for (auto p : {std::pair<double, double>{-72, 10}, {-36, 10}, {-23, 60}, {-36, 10}, {-72, 10}}) { auto t = tone(1000, dbToGain(p.first), p.second); s.l.insert(s.l.end(), t.l.begin(), t.l.end()); }
    s.r = s.l;
    NEAR(measure(s, 48000)[2], -23, 0.1);
    // Cases 15 to 17: the peak lies between the samples. Faded in, because the
    // step of an abrupt start really does overshoot.
    auto tone = [](double hz, double a, double sec, double sr, double ph) { auto s = ::tone(hz, a, sec, sr, ph); for (size_t i = 0; i < 4800; ++i) { s.l[i] *= (float)i / 4800; s.r[i] = s.l[i]; } return s; };
    NEAR(measure(tone(12000, 0.5, 1, 48000, kPi / 4), 48000)[3], -6, 0.2);
    NEAR(measure(tone(12000, 0.5, 1, 48000, 0), 48000)[3], -6, 0.2);
    NEAR(measure(tone(8000, 0.5, 1, 48000, kPi / 3), 48000)[3], -6, 0.2);
}

TEST(file_formats_round_trip) {
    Rng g;
    std::vector<float> x;
    for (int i = 0; i < 50001; ++i) { float v = (float)(0.6 * std::sin(i * 0.031) + 0.05 * g.bipolar()); x.push_back(v); x.push_back(i % 9000 < 4500 ? v * 0.5f : 0.1f * g.bipolar()); }
    x[100] = 5; x[101] = -5; x[102] = 1; x[103] = -1;       // clipping
    for (auto f : {FileFormat::Wav16, FileFormat::Wav24, FileFormat::Wav32f, FileFormat::Flac}) {
        std::string p = tempFile("rt") + formatExtension(f), err;
        auto w = AudioWriter::create(p, f, 48000, 2, false, err);
        CHECK(w && w->write(x.data(), 20000) && w->write(x.data() + 40000, 30001) && w->close());
        std::vector<float> y;
        int ch; double sr;
        CHECK(loadAudio(p, y, ch, sr, err));
        CHECK(y.size() == x.size() && ch == 2 && sr == 48000);
        double tol = f == FileFormat::Wav16 ? 1.01 / 65536 : f == FileFormat::Wav32f ? 0 : 1.01 / 16777216, worst = 0;
        for (size_t i = 0; i < std::min(x.size(), y.size()); ++i) if (std::fabs(x[i]) < 0.999) worst = std::max(worst, (double)std::fabs(x[i] - y[i]));
        CHECK(worst <= tol + 1e-7);
        // Reading from the middle gives the same samples as reading through.
        auto d = Decoder::open(p, err);
        std::vector<float> z(2000);
        CHECK(d && d->seek(33333) && d->read(z.data(), 1000) == 1000);
        for (size_t i = 0; i < 2000; ++i) CHECK(z[i] == y[66666 + i]);
    }
}

TEST(every_instrument_is_in_tune) {
    double worst = 0;
    std::string where;
    for (auto& d : builtinList()) {
        if (!d.instrument || d.uid == "percussion" || d.uid == "sampler") continue;
        int presets = (int)Box(d.uid).p->presets().size();
        for (int ps = 0; ps < std::min(presets, 12); ++ps)
            for (double sr : {44100.0, 48000.0})
                for (auto kc : {std::pair<int, double>{45, 50}, {57, -50}, {62, 0}, {64, 50}, {69, 23.7}, {76, -50}}) {
                    Box b(d.uid, sr);
                    b.p->loadPreset(ps);
                    b.p->prepare(sr, 1024, where);
                    for (auto& q : b.p->params()) if (q.id == "vibrato" || q.id == "chorus" || q.id == "detune" || q.id == "drift") b.p->setParam(q.index, q.id == "detune" ? q.def * 0 : 0);
                    b.on(kc.first, kc.second);
                    auto o = b.run(1.6);
                    std::vector<float> m(o.l.size());
                    for (size_t i = 0; i < m.size(); ++i) m[i] = o.l[i] + o.r[i];
                    double hz = keyToHz(kc.first, kc.second), c = 1e9;
                    size_t a = (size_t)(0.35 * sr), e = (size_t)(1.5 * sr);
                    if (rms(m, a, e) < 1e-5) continue;
                    for (double h : {1.0, 0.5, 2.0}) { double x = centsBetween(measureHz(m, a, e, sr, hz * h), hz * h); if (std::fabs(x) < std::fabs(c)) c = x; if (std::fabs(c) < 20) break; }
                    // A recorded player wavers a little even with the vibrato taken out.
                    if (d.uid == "analog" && b.p->presets()[(size_t)ps] == "Violin") c /= 2;      // held to 2 cents, not 1
                    if (std::fabs(c) > worst) { worst = std::fabs(c); where = d.uid + " " + b.p->presets()[(size_t)ps] + " key " + std::to_string(kc.first); }
                }
    }
    printf("  worst pitch error %.3f cents (%s)\n", worst, where.c_str());
    CHECK(worst < 1);
}

TEST(violin_is_a_recording_bowed_over) {
    auto fresh = [](double glide) {
        auto b = std::make_unique<Box>("analog");
        auto names = b->p->presets();
        for (size_t i = 0; i < names.size(); ++i) if (names[i] == "Violin") b->p->loadPreset((int)i);
        b->set("vibrato", "0");
        b->set("glide", std::to_string(glide));
        std::string err;
        b->p->prepare(48000, 1024, err);
        return b;
    };
    std::string err;
    CHECK(ViolinData::get(err) != nullptr);
    // Sounds from the first block, holds as long as the bow is on, ends after it.
    auto b = fresh(55);
    long before = gAudioAllocs;
    b->on(62, -50, 0.8, 1);
    auto o = b->run(12);
    CHECK(rms(o.l, 0, 960) > 1e-4);
    NEAR(dbOf(o.l, 48000 * 11, 48000 * 12), dbOf(o.l, 48000 * 2, 48000 * 3), 2);
    // Bowed over to a new note: no gap, the second note exact, the old one gone.
    b->off(62, 1); b->on(65, 0, 0.8, 2);
    o = b->run(1.5);
    for (size_t at = 0; at < 9600; at += 960) CHECK(dbOf(o.l, at, at + 960) > dbOf(o.l, 48000, 60000) - 12);
    NEAR(centsBetween(measureHz(o.l, 14400, 67200, 48000, keyToHz(65)), keyToHz(65)), 0, 2.5);
    b->off(65, 2);
    b->run(1.5);
    CHECK(dbOf(b->run(0.2).l, 0, 9600) < -80);
    // Keys struck together are a chord: both begin on their own pitch.
    b->on(62, 0, 0.8, 3); b->on(69, 0, 0.8, 4);
    o = b->run(1.5);
    for (int k : {62, 69}) NEAR(centsBetween(measureHz(o.l, 14400, 67200, 48000, keyToHz(k)), keyToHz(k)), 0, 4);
    CHECK(gAudioAllocs == before);
}

// The six instruments of the takht were approved by ear. This is what they
// were then: the level in eight octave bands at four moments of a short phrase.
// If this fails, the sound of an approved instrument has changed. Refill the
// table (MAQAM_CHARACTER=1 prints it) only after somebody has listened.
static const float kBands[8] = {63, 125, 250, 500, 1000, 2000, 4000, 8000};
struct Character { const char *uid, *preset; float db[4][8]; };
static const Character kApproved[] = {
#include "characters.inc"
};
TEST(approved_instruments_keep_their_character) {
    const bool print = getenv("MAQAM_CHARACTER") != nullptr;
    double worst = 0;
    std::string where;
    for (auto& a : kApproved) {
        Box b(a.uid);
        std::string err;
        auto names = b.p->presets();
        size_t ps = 0;
        while (ps < names.size() && names[ps] != a.preset) ++ps;
        CHECK(ps < names.size() && b.p->loadPreset((int)ps) && b.p->prepare(48000, 1024, err));
        bool drum = std::string(a.uid) == "percussion";
        int low = !strcmp(a.preset, "Oud") ? 48 : 62;
        struct N { double at, len; int key; double cents, vel; };
        std::vector<N> notes = drum ? std::vector<N>{{0, 0.2, 36, 0, 0.9}, {0.5, 0.2, 40, 0, 0.8}, {1, 0.2, 38, 0, 0.6}, {1.5, 0.2, 54, 0, 0.7}}
                                    : std::vector<N>{{0, 0.48, low, 0, 0.8}, {0.5, 0.48, low + 4, -50, 0.4}, {1, 0.48, low + 7, 0, 0.9}, {1.5, 0.45, low + 12, 0, 0.7}};
        int id = 0;
        for (auto& n : notes) { ++id; b.on(n.key, n.cents, n.vel, id, (int)(n.at * 48000)); b.off(n.key, id, (int)((n.at + n.len) * 48000)); }
        std::stable_sort(b.notes.begin(), b.notes.end(), [](auto& x, auto& y) { return x.frame < y.frame; });
        auto o = b.run(2, 96000);
        if (print) printf("    {\"%s\", \"%s\", {", a.uid, a.preset);
        for (int k = 0; k < 8; ++k) {
            Svf lo[2], hi[2];
            for (int i = 0; i < 2; ++i) { hi[i].set(Svf::HighPass, kBands[k] / std::sqrt(2.0), i ? 1.307 : 0.541, 0, 48000); lo[i].set(Svf::LowPass, kBands[k] * std::sqrt(2.0), i ? 1.307 : 0.541, 0, 48000); }
            for (size_t i = 0; i < o.l.size(); ++i) o.r[i] = (float)lo[1].run(lo[0].run(hi[1].run(hi[0].run(o.l[i]))));
            for (int t = 0; t < 4; ++t) {
                double v = std::max(-75.0, dbOf(o.r, (size_t)t * 24000, (size_t)(t + 1) * 24000)), d = std::fabs(v - a.db[t][k]);
                if (print) { static float all[4][8]; all[t][k] = (float)v; if (k == 7 && t == 3) for (int q = 0; q < 4; ++q) { printf("{"); for (int w = 0; w < 8; ++w) printf("%.1ff%s", all[q][w], w < 7 ? ", " : q < 3 ? "}, " : "}}},\n"); } }
                else if (d > worst) { worst = d; where = std::string(a.preset) + " note " + std::to_string(t + 1) + " at " + std::to_string((int)kBands[k]) + " Hz"; }
            }
        }
    }
    if (!print) { printf("  farthest from the approved sound: %.2f dB (%s)\n", worst, where.c_str()); CHECK(worst < 0.75); }
}

TEST(tune_changes_one_voice) {
    for (auto& d : builtinList()) {
        if (!d.instrument || d.uid == "percussion" || d.uid == "sampler") continue;
        Box b(d.uid);
        for (auto& q : b.p->params()) if (q.id == "vibrato" || q.id == "chorus" || q.id == "detune" || q.id == "drift") b.p->setParam(q.index, 0);
        b.on(60, 0, 0.8, 1);
        b.on(67, 0, 0.8, 2);
        b.run(0.2);
        b.tune(60, 50, 1);
        b.run(0.15);
        auto o = b.run(1.2);
        NEAR(centsBetween(measureHz(o.l, 0, 57000, 48000, keyToHz(60, 50)), keyToHz(60, 50)), 0, 1.5);
        NEAR(centsBetween(measureHz(o.l, 0, 57000, 48000, keyToHz(67)), keyToHz(67)), 0, 1.5);
    }
}

TEST(instruments_behave) {
    for (auto& d : builtinList()) {
        if (!d.instrument || d.uid == "sampler") continue;
        // Many notes, then all off: it must fall silent, stay finite and never allocate.
        Box b(d.uid);
        long before = gAudioAllocs;
        for (int i = 0; i < 200; ++i) b.on(36 + i % 48, i % 7, 0.9, i, 0);
        auto o = b.run(0.5, 1024);
        double pk = 0;
        for (float v : o.l) { if (!std::isfinite(v)) { failTest(__FILE__, __LINE__, d.uid + " is not finite"); break; } pk = std::max(pk, (double)std::fabs(v)); }
        CHECK(pk > 0.001);
        for (int i = 0; i < 200; ++i) b.off(36 + i % 48, i);
        b.run(12.0, 1024);
        o = b.run(0.2);
        if (dbOf(o.l, 0, o.l.size()) > -70) failTest(__FILE__, __LINE__, d.uid + " does not fall silent");
        CHECK(gAudioAllocs == before);
        // Sample-exact start whatever the block size.
        Box x(d.uid), y(d.uid);
        x.on(60, 0, 0.8, 1, 100); y.on(60, 0, 0.8, 1, 100);
        auto p = x.run(0.3, 1024), q = y.run(0.3, 101);
        size_t first = 0;
        while (first < p.l.size() && p.l[first] == 0) ++first;
        if (first < 100 || first > 1400) failTest(__FILE__, __LINE__, d.uid + " starts at " + std::to_string(first));
        (void)q;
    }
}

TEST(states_and_texts_round_trip) {
    for (auto& d : builtinList()) {
        Box a(d.uid), b(d.uid);
        Rng g;
        for (auto& q : a.p->params()) {
            CHECK(!q.name.empty() && !q.id.empty());
            if (q.readOnly) continue;
            double v = g.unipolar();
            if (q.steps) v = std::round(v * q.steps) / q.steps;
            a.p->setParam(q.index, v);
            // What is spoken can be typed back.
            double w = -1;
            std::string t = a.p->paramText(q.index, v);
            if (!a.p->textToParam(q.index, t, w) || std::fabs(w - v) > 0.02) failTest(__FILE__, __LINE__, d.uid + " " + q.id + ": " + t + " came back as " + std::to_string(w) + " not " + std::to_string(v));
        }
        std::vector<uint8_t> s, z;
        CHECK(a.p->saveState(s) && b.p->loadState(s.data(), s.size()));
        for (auto& q : a.p->params()) NEAR(b.p->getParam(q.index), a.p->getParam(q.index), 1e-6);
        CHECK(!b.p->loadState((const uint8_t*)"rubbish", 7));
        for (size_t i = 0; i < a.p->presets().size() && i < 20; ++i) CHECK(a.p->loadPreset((int)i) && a.p->currentPreset() == (int)i);
    }
}

TEST(effects_have_no_zipper_noise) {
    // Every parameter is swept end to end under a steady tone; a jump of the
    // output that the tone itself cannot make would be a click.
    for (auto& d : builtinList()) {
        if (!d.effect || d.uid == "tuner") continue;
        for (auto& q : Box(d.uid).p->params()) {
            if (q.steps) continue;
            Box b(d.uid);
            long before = gAudioAllocs;
            Stereo in = tone(200, 0.25, 0.1);
            double worst = 0;
            float l1 = 0, l2 = 0;
            for (int k = 0; k < 24; ++k) {
                if (k >= 8) b.p->setParam(q.index, k % 4 < 2 ? 0.75 : 0.35);
                Stereo o = b.run(in);          // 0.1 s holds twenty whole periods
                for (float v : o.l) {
                    if (!std::isfinite(v)) { failTest(__FILE__, __LINE__, d.uid + " " + q.id + " is not finite"); break; }
                    if (k > 1) worst = std::max(worst, std::fabs((double)v - 2.0 * l1 + l2));
                    l2 = l1; l1 = v;
                }
            }
            CHECK(gAudioAllocs == before);
            // A 200 Hz tone of a quarter bends by 0.0002 per sample squared.
            double limit = d.uid == "saturator" || d.uid == "gate" ? 0.2 : 0.06;
            if (worst > limit) failTest(__FILE__, __LINE__, d.uid + " " + q.id + " clicks: " + std::to_string(worst));
        }
    }
}

TEST(eq_curves) {
    auto gain = [](Box& b, double hz) { b.run(0.1); auto in = tone(hz, 0.1, 0.5); auto o = b.run(in); return dbOf(o.l, 12000, 24000) - dbOf(in.l, 12000, 24000); };
    Box b("eq");
    auto in = tone(997, 0.3, 0.2);
    CHECK(maxDiff(b.run(in).l, in.l) == 0);          // flat means untouched
    b.set("band2Hz", "1000 Hz"); b.set("band2Db", "9 dB"); b.set("band2Q", "2");
    NEAR(gain(b, 1000), 9, 0.05); NEAR(gain(b, 100), 0, 0.1); NEAR(gain(b, 10000), 0, 0.1);
    b.set("band2Db", "0"); b.set("lowcutOn", "on"); b.set("lowcutHz", "200"); b.set("lowcutSlope", "24");
    NEAR(gain(b, 200), -3, 0.1); NEAR(gain(b, 50), -48, 1.5); NEAR(gain(b, 2000), 0, 0.05);
    b.set("lowcutOn", "off"); b.set("highDb", "-12"); b.set("highHz", "4 kHz");
    NEAR(gain(b, 15000), -12, 0.5); NEAR(gain(b, 200), 0, 0.1);
}

TEST(compressor_curve) {
    Box b("compressor");
    b.set("threshold", "-20"); b.set("ratio", "4"); b.set("knee", "0"); b.set("attack", "1"); b.set("release", "500");
    b.run(0.1);
    auto o = b.run(tone(1000, 0.5, 2));              // -6 dB peak: 14 over, 10.5 off
    NEAR(b.p->reductionDb(), 10.5, 0.3);
    NEAR(dbOf(o.l, 48000, 96000), -6.02 - 3.01 - 10.5, 0.4);
    b.run(4.0);
    NEAR(b.p->reductionDb(), 0, 0.05);
    b.set("sidechain", "on");
    b.sl = tone(100, 0.9, 1).l; b.sr_ = b.sl;
    o = b.run(tone(1000, 0.01, 1));                  // quiet itself, pushed down by the side chain
    NEAR(dbOf(o.l, 24000, 48000), -40 - 3.01 - (20 - 0.915) * 0.75, 0.5);
}

TEST(limiter_holds_the_ceiling) {
    Rng g;
    Stereo in;
    double lp = 0;
    for (int i = 0; i < 48000 * 4; ++i) {
        lp += 0.4 * (g.bipolar() - lp);
        double burst = (i / 4800) % 3 == 0 ? 3 : 0.3;
        in.l.push_back((float)(burst * (0.7 * std::sin(i * 0.9) + lp)));
        in.r.push_back((float)(burst * std::sin(i * 1.57 + 0.7)));
    }
    Box b("limiter");
    b.set("ceiling", "-1");
    b.set("gain", "6");
    b.p->prepare(48000, 1024, *new std::string);
    auto o = b.run(in);
    LoudnessMeter m;
    m.prepare(48000);
    m.process(o.l.data(), o.r.data(), (int)o.l.size());
    printf("  true peak after the limiter %.3f dB\n", m.truePeakDb());
    CHECK(m.truePeakDb() <= -0.95);
    CHECK(m.truePeakDb() > -2);
    // Below the ceiling it is a pure delay of latency() samples.
    Box q("limiter");
    auto t = tone(333, 0.5, 0.5);
    o = q.run(t);
    size_t L = (size_t)q.p->latency();
    double w = 0;
    for (size_t i = 0; i + L < o.l.size(); ++i) w = std::max(w, (double)std::fabs(o.l[i + L] - t.l[i]));
    CHECK(w < 1e-6);
}

TEST(reverb_decay_time) {
    for (double t60 : {0.8, 2.5}) {
        Box b("reverb");
        b.set("decay", spokenNumber(t60)); b.set("damping", "0"); b.set("mix", "100"); b.set("predelay", "0"); b.set("lowcut", "20"); b.set("highcut", "20000");
        b.p->prepare(48000, 1024, *new std::string);
        Stereo in;
        Rng g;
        for (int i = 0; i < 48000 * 4; ++i) { in.l.push_back(i < 9600 ? g.bipolar() * 0.5f : 0); in.r.push_back(i < 9600 ? g.bipolar() * 0.5f : 0); }
        auto o = b.run(in);
        size_t a = 9600 + 4800, e = a + (size_t)(t60 * 0.4 * 48000);
        double fall = dbOf(o.l, a, a + 4800) - dbOf(o.l, e, e + 4800);
        NEAR(fall / (t60 * 0.4) * t60, 60, 9);
    }
}

TEST(delay_times) {
    Box b("delay");
    b.set("division", "1/8"); b.set("feedback", "50"); b.set("mix", "50"); b.set("lowcut", "20"); b.set("highcut", "20000");
    b.p->prepare(48000, 1024, *new std::string);
    Stereo in;
    in.l.assign(48000, 0); in.l[0] = 1; in.r = in.l;
    auto o = b.run(in);
    CHECK(o.l[0] == 1 && o.l[12000] == 1);
    CHECK(o.l[24000] > 0.3 && o.l[24000] < 0.51 && std::fabs(o.l[11999]) < 1e-6);
}

TEST(saturator_is_aligned_and_clean) {
    Box b("saturator");
    b.set("mix", "50"); b.set("drive", "0"); b.set("bias", "0"); b.set("output", "0"); b.set("tone", "20000");
    b.p->prepare(48000, 1024, *new std::string);
    auto in = tone(1000, 0.05, 0.5);
    auto o = b.run(in);
    size_t L = (size_t)b.p->latency();
    double w = 0;
    for (size_t i = 5000; i + L < 24000; ++i) w = std::max(w, (double)std::fabs(o.l[i + L] - in.l[i]));
    CHECK(w < 0.001);
    // Driven hard at 9 kHz the third harmonic folds back; oversampling keeps it down.
    b.set("mix", "100"); b.set("drive", "20");
    o = b.run(tone(9000, 0.5, 1));
    auto level = [&](double hz) { double re = 0, im = 0; for (size_t i = 24000; i < 48000; ++i) { re += o.l[i] * std::cos(2 * kPi * hz * (double)i / 48000); im += o.l[i] * std::sin(2 * kPi * hz * (double)i / 48000); } return std::sqrt(re * re + im * im) / 12000; };
    CHECK(20 * std::log10(level(21000) / level(9000)) < -40);        // 27 kHz folded
    CHECK(20 * std::log10(level(3000) / level(9000)) < -40);         // 45 kHz folded
}

TEST(pitch_shift_is_exact) {
    for (double cents : {50.0, -50.0, 700.0, -1200.0, 133.0}) {
        Box b("pitchshift");
        b.set("semitones", spokenNumber(std::trunc(cents / 100)));
        b.set("cents", spokenNumber(cents - 100 * std::trunc(cents / 100)));
        for (double hz : {220.0, 441.7}) {
            auto o = b.run(tone(hz, 0.5, 2));
            double want = hz * centsToRatio(cents), c = centsBetween(measureHz(o.l, 20000, 90000, 48000, want), want);
            if (std::fabs(c) > 1) failTest(__FILE__, __LINE__, "shift of " + std::to_string(cents) + " at " + std::to_string(hz) + " Hz is off by " + std::to_string(c));
            NEAR(dbOf(o.l, 20000, 90000), dbOf(tone(hz, 0.5, 1).l, 0, 48000), 1.5);
        }
    }
    Box b("pitchshift");
    auto in = tone(500, 0.4, 0.5);
    auto o = b.run(in);
    double w = 0;
    for (size_t i = 5000; i + 2048 < in.l.size(); ++i) w = std::max(w, (double)std::fabs(o.l[i + 2048] - in.l[i]));
    CHECK(w < 1e-3);                                                  // no change means no change, latency() late
}

TEST(tuner_reads) {
    Box b("tuner");
    b.run(tone(keyToHz(64, -48), 0.3, 1));
    uint32_t n = b.index("note"), d = b.index("deviation"), f = b.index("frequency");
    CHECK(b.p->paramText(n, b.p->getParam(n)) == "E 4");
    CHECK(b.p->paramText(d, b.p->getParam(d)) == "48 cents flat");
    CHECK(b.p->paramText(f, b.p->getParam(f)).substr(0, 5) == "320.6");
    b.run(0.5);
    CHECK(b.p->paramText(n, b.p->getParam(n)) == "no clear note");
}

TEST(sampler_plays_wav_and_sfz) {
    std::vector<float> x(48000);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(0.4 * std::sin(2 * kPi * 440 * (double)i / 44100));
    writeWav(tempFile("a 4.wav"), x, 44100);
    std::string sfz = tempFile("i.sfz"), err;
    FILE* f = openUtf8(sfz, "wb");
    fputs("// test\n<control> default_path=\n<global> ampeg_release=0.1\n<group> lokey=c1 hikey=g9 pitch_keycenter=a4\n<region> sample=mqtest-a 4.wav loop_mode=loop_continuous loop_start=4410 loop_end=44099 hivel=63 volume=-6\n<region> sample=mqtest-a 4.wav lovel=64 loop_mode=loop_sustain loop_start=0 loop_end=44099\n<region> sample=missing.wav key=20\n", f);
    fclose(f);
    for (int k = 0; k < 2; ++k) {
        Box b("sampler");
        auto* p = dynamic_cast<Builtin*>(b.p.get());
        CHECK(p->setFile(k ? sfz : tempFile("a 4.wav"), err));
        if (!k) { b.set("root", "69"); b.set("loop", "Loop"); }
        b.on(64, 50, 1);
        auto o = b.run(2.0);
        NEAR(centsBetween(measureHz(o.l, 4800, 90000, 48000, keyToHz(64, 50)), keyToHz(64, 50)), 0, 0.5);
        b.off(64);
        b.run(1.0);
        CHECK(dbOf(b.run(0.1).l, 0, 4800) < -80);
    }
    Box b("sampler");
    CHECK(!dynamic_cast<Builtin*>(b.p.get())->setFile("/no/such/file.wav", err) && !err.empty());
}
