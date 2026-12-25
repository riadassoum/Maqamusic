// Clips made longer, shorter, higher and lower; gain reduction in the meters.
#include "core/stretch.h"
#include "io/audiofile.h"
#include "test.h"
using namespace mqt;

static std::vector<float> stretched(const std::vector<float>& x, double factor) {
    std::string a = tempFile("in.wav"), b = tempFile("out.wav"), err;
    writeWav(a, x, 48000);
    std::atomic<bool> no{false};
    std::vector<float> y;
    int ch = 0;
    double sr = 0;
    CHECK(stretchFile(a, b, factor, no, err) && loadAudio(b, y, ch, sr, err) && ch == 1 && sr == 48000);
    return y;
}
static double db(double x) { return 20 * std::log10(x + 1e-12); }

TEST(stretch_keeps_pitch_and_level) {
    std::vector<float> x(48000 * 3);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(0.3 * std::sin(i * 2 * kPi * 220.3 / 48000) + 0.1 * std::sin(i * 2 * kPi * 1387 / 48000));
    for (double f : {0.5, 0.8, 1.0293022366, 1.5, 2.0, 4.0}) {
        auto y = stretched(x, f);
        CHECK(y.size() == (size_t)std::llround(x.size() * f));
        size_t a = y.size() / 4, b = std::min(y.size() * 3 / 4, a + 96000);
        for (double hz : {220.3, 1387.0}) NEAR(centsBetween(measureHz(y, a, b, 48000, hz), hz), 0, 0.1);
        NEAR(db(rms(y, a, b)), db(rms(x, 24000, 120000)), 0.2);
        // What is left after both tones are taken out: roughness of the method.
        double rest = 0;
        for (size_t at = a; at + 4800 <= b; at += 4800) {
            // least squares against sine and cosine of both
            double m[4][5] = {{0}};
            for (size_t i = 0; i < 4800; ++i) {
                double v[5] = {std::sin(i * 2 * kPi * 220.3 / 48000), std::cos(i * 2 * kPi * 220.3 / 48000), std::sin(i * 2 * kPi * 1387 / 48000), std::cos(i * 2 * kPi * 1387 / 48000), y[at + i]};
                for (int p = 0; p < 4; ++p) for (int q = 0; q < 5; ++q) m[p][q] += v[p] * v[q];
            }
            for (int p = 0; p < 4; ++p) for (int q = 0; q < 4; ++q) if (q != p) { double k = m[q][p] / m[p][p]; for (int c = 0; c < 5; ++c) m[q][c] -= k * m[p][c]; }
            double e = 0;
            for (size_t i = 0; i < 4800; ++i) {
                double v = y[at + i] - m[0][4] / m[0][0] * std::sin(i * 2 * kPi * 220.3 / 48000) - m[1][4] / m[1][1] * std::cos(i * 2 * kPi * 220.3 / 48000) - m[2][4] / m[2][2] * std::sin(i * 2 * kPi * 1387 / 48000) - m[3][4] / m[3][3] * std::cos(i * 2 * kPi * 1387 / 48000);
                e += v * v;
            }
            rest = std::max(rest, std::sqrt(e / 4800));
        }
        printf("  factor %.3f: roughness %.1f dB below the tones\n", f, db(rms(y, a, b)) - db(rest));
        CHECK(db(rms(y, a, b)) - db(rest) > 45);
    }
}

TEST(stretch_keeps_attacks_sharp_and_single) {
    // Decaying strokes twice a second, as a drum would play them.
    std::vector<float> x(48000 * 4);
    std::vector<size_t> at;
    for (size_t p = 12000; p + 20000 < x.size(); p += 24000) {
        at.push_back(p);
        for (size_t i = 0; i < 20000; ++i) x[p + i] += (float)(0.6 * std::exp(-(double)i / 2400) * std::sin(i * 2 * kPi * 400 / 48000 + 1.2));
    }
    for (double f : {0.7, 1.3, 2.0}) {
        auto y = stretched(x, f);
        for (size_t p : at) {
            size_t q = (size_t)std::llround(p * f), hit = 0;
            double before = 0, top = 0;
            for (size_t i = q - 2400; i < q + 2400; ++i) top = std::max(top, (double)std::fabs(y[i]));
            for (size_t i = q - 2400; i < q - 200; ++i) before = std::max(before, (double)std::fabs(y[i]));
            for (size_t i = q - 2400; i < q + 2400 && !hit; ++i) if (std::fabs(y[i]) > 0.5 * top) hit = i;
            CHECK(std::fabs((double)hit - (double)q) < 0.004 * 48000);     // on time
            CHECK(db(before) - db(top) < -30);                             // nothing in advance
            NEAR(db(top), db(0.6), 2);                                     // as hard as it was
        }
    }
}

TEST(clips_stretch_and_shift_in_the_project) {
    std::vector<float> x(96000);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(0.4 * std::sin(i * 2 * kPi * 300 / 48000));
    std::string f = tempFile("tone.wav");
    writeWav(f, x, 48000);
    auto clip = [&](double stretch, double pitch, double offset = 0) {
        json t = midiTrack("t", json::array());
        t["clips"] = json::array({{{"id", "c"}, {"kind", "audio"}, {"file", f}, {"len", 20}, {"offset", offset}, {"stretch", stretch}, {"pitch", pitch}}});
        return t;
    };
    Rig r;
    r.e.useVirtualDevice(48000);
    struct Case { double stretch, pitch, offset; };
    for (Case c : {Case{1, 50, 0}, Case{1, -1200, 0}, Case{1.5, 0, 0}, Case{0.75, 37.5, 0}, Case{2, -150, 0.5}}) {
        r.events.clear();
        json a = r.call("track.put", clip(c.stretch, c.pitch, c.offset));
        if (a.contains("preparing")) {
            CHECK(a["preparing"][0] == "c");
            json e = r.waitEvent("clip.ready", 20);
            CHECK(e["track"] == "t" && e["clip"] == "c");
        }
        r.e.flush();
        r.play(0);
        auto o = r.run(48000 * 5, {480, 333, 1024});
        r.call("transport.stop");
        r.run(4800);
        double hz = 300 * std::exp2(c.pitch / 1200), end = (2 - c.offset) * c.stretch * 48000;
        NEAR(centsBetween(measureHz(o.l, 9600, 48000, 48000, hz), hz), 0, 0.1);
        CHECK(rms(o.l, (size_t)end - 3000, (size_t)end - 1500) > 0.2);      // sounds to its end
        CHECK(rms(o.l, (size_t)end + 1500, (size_t)end + 9600) < 1e-4);     // and no longer
        // A render is the same sound, and waits for a copy that is not ready.
        std::string w = tempFile("r.wav"), err;
        json d = r.render({{"file", w}, {"from", 0}, {"to", 8}, {"format", "wav32f"}});
        std::vector<float> y;
        int ch; double sr;
        CHECK(loadAudio(w, y, ch, sr, err));
        double worst = 0;
        for (size_t i = 4800; i < 48000 * 3; ++i) worst = std::max(worst, (double)std::fabs(y[i * 2] - o.l[i]));
        CHECK(worst < 1e-4);
    }
    // Rendered straight away: nothing is left out.
    r.call("track.put", clip(1.7, 20));
    std::string w = tempFile("now.wav"), err;
    r.render({{"file", w}, {"from", 0}, {"to", 4}, {"format", "wav32f"}});
    std::vector<float> y;
    int ch; double sr;
    CHECK(loadAudio(w, y, ch, sr, err) && rms(y, 48000, 96000) > 0.2);
    // Untouched clips take no detour.
    CHECK(!r.call("track.put", clip(1, 0)).contains("preparing"));
    // A file that is not there is a warning or an event, never a crash.
    f = tempFile("nothing.wav");
    if (r.call("track.put", clip(2, 0)).contains("preparing")) CHECK(r.waitEvent("clip.failed", 10)["e"].get<std::string>().size() > 5);
    CHECK(!r.code("render.start", {{"file", w}, {"from", 0}, {"to", 1}}).empty());
}

TEST(meters_tell_gain_reduction) {
    Rig r;
    r.e.useVirtualDevice(48000);
    json notes = json::array({note(0, 100, 57, 0, 1)});
    r.call("track.put", midiTrack("t", notes));
    r.call("fx.add", {{"track", "t"}, {"index", 0}, {"fx", "i"}, {"format", "builtin"}, {"uid", "analog"}});
    r.call("fx.add", {{"track", "t"}, {"index", 1}, {"fx", "c"}, {"format", "builtin"}, {"uid", "compressor"}});
    r.call("fx.param", {{"fx", "c"}, {"param", "threshold"}, {"text", "-40"}});
    r.e.flush();
    r.play(0);
    r.run(48000);
    json m = r.call("meter.get");
    CHECK(m["t"]["reduction"].size() == 1 && m["t"]["reduction"]["c"].get<double>() > 3);
    CHECK(m["t"]["reduction"]["c"] == r.call("fx.meter", {{"fx", "c"}})["reductionDb"]);
    CHECK(!m["master"].contains("reduction"));
    r.call("fx.bypass", {{"fx", "c"}, {"on", true}});
    CHECK(r.call("meter.get")["t"]["reduction"]["c"] == 0);
}
