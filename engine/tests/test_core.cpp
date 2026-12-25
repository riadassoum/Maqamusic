// Timing, routing, compensation, loops, automation, streaming, rendering.
#include "test.h"
using namespace mqt;

static void addFx(Rig& r, const std::string& track, const std::string& id, const std::string& uid, const std::string& format = "test") {
    r.call("fx.add", {{"track", track}, {"index", 99}, {"fx", id}, {"format", format}, {"uid", uid}});
}
static std::vector<size_t> hits(const std::vector<float>& x, float level = 0.01f) {
    std::vector<size_t> v;
    for (size_t i = 0; i < x.size(); ++i) if (std::fabs(x[i]) > level) v.push_back(i);
    return v;
}

TEST(tempo_map) {
    TempoMap t;
    t.set({{0, 120}, {8, 60}, {12, 90}}, {{0, 4, 4}, {8, 6, 8}, {14, 3, 4}});
    NEAR(t.beatToSeconds(8), 4, 1e-12);
    NEAR(t.beatToSeconds(12), 8, 1e-12);
    NEAR(t.beatToSeconds(-2), -1, 1e-12);
    for (double b : {-3.0, 0.0, 3.3, 8.0, 9.7, 12.0, 100.25}) NEAR(t.secondsToBeat(t.beatToSeconds(b)), b, 1e-9);
    CHECK(t.barAt(7.99).bar == 1);
    CHECK(t.barAt(8).bar == 2 && t.barAt(8).num == 6);
    CHECK(t.barAt(11).bar == 3);
    CHECK(t.barAt(14).bar == 4);
    CHECK(t.barAt(-0.5).bar == -1);
    NEAR(t.barToBeat(3), 11, 1e-9);
    NEAR(t.barToBeat(5), 17, 1e-9);
    t.set({{0, -5}, {NAN, 3}}, {{0, 0, 0}});
    CHECK(t.beatToSeconds(1) > 0);
}

TEST(notes_are_sample_exact) {
    Rig r;
    r.call("project.set", {{"tempo", json::array({{{"beat", 0}, {"bpm", 97.3}}, {{"beat", 5}, {"bpm", 141}}})}});
    json notes = json::array();
    std::vector<double> at;
    for (int i = 0; i < 60; ++i) { double p = i * 0.337; at.push_back(p); notes.push_back(note(p, 0.1, 60)); }
    r.call("track.put", midiTrack("t", notes));
    addFx(r, "t", "f", "impulse");
    TempoMap t;
    t.set({{0, 97.3}, {5, 141}}, {});
    for (auto blocks : std::vector<std::vector<int>>{{480}, {1}, {64, 1000, 7, 333}}) {
        r.play();
        auto h = hits(r.run(480000, blocks).l);
        CHECK(h.size() == at.size());
        for (size_t i = 0; i < std::min(h.size(), at.size()); ++i) CHECK((int64_t)h[i] == t.beatToFrame(at[i], 48000));
    }
}

TEST(latency_compensation_null) {
    // Two paths carry the same clicks; one is turned upside down by a wave file
    // and all take different detours. Compensated, they cancel to nothing.
    Rig r;
    json notes = json::array();
    for (int i = 0; i < 16; ++i) notes.push_back(note(i * 0.51, 0.2, 60));
    r.call("track.put", {{"id", "bus"}, {"name", "bus"}, {"kind", "bus"}});
    json a = midiTrack("a", notes), b = midiTrack("b", notes), c = midiTrack("c", notes);
    b["sends"] = json::array({{{"to", "bus"}, {"level", 0}}});
    b["output"] = "bus";
    r.call("track.put", a);
    r.call("track.put", b);
    for (auto id : {"a", "b"}) addFx(r, id, std::string("i") + id, "impulse");
    addFx(r, "a", "d1", "delay:701");
    addFx(r, "bus", "d2", "delay:1234");
    addFx(r, "b", "d3", "delay:64");
    r.play();
    auto s = r.run(300000, {512, 100});
    auto h = hits(s.l);
    CHECK(h.size() == 16);
    int64_t total = 1234 + 64;
    for (size_t i = 0; i < h.size(); ++i) {
        CHECK((int64_t)h[i] == std::llround(i * 0.51 * 24000) + total);
        NEAR(s.l[h[i]], 3, 1e-5);   // a once, b through its output and its send
    }
    CHECK(r.call("device.status")["pluginLatencyMs"].get<double>() > 27);
    // A bypassed plug-in keeps its place in time.
    r.call("fx.bypass", {{"fx", "d1"}, {"on", true}});
    r.play();
    CHECK(hits(r.run(300000).l).size() == 16);
}

TEST(loop_is_seamless) {
    Rig r;
    const int n = 48000;
    std::vector<float> x((size_t)n * 3);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(0.5 * std::sin(2 * kPi * 480 * (double)i / 48000));
    std::string f = tempFile("sine.wav");
    writeWav(f, x, 48000);
    r.call("project.set", {{"loop", {{"on", true}, {"start", 1}, {"end", 3}}}});
    json t = midiTrack("t", json::array({note(1, 0.5, 60), note(2.5, 2, 62)}));
    t["clips"].push_back({{"id", "a"}, {"kind", "audio"}, {"file", f}, {"pos", 0}, {"len", 6}});
    json u = midiTrack("u", json::array({note(1, 0.5, 60), note(2.5, 2, 62)}));
    json v = midiTrack("a", json::array());
    v["clips"] = json::array({t["clips"][1]});
    r.call("track.put", v);
    r.play();
    auto s = r.run(240000, {479, 1024});
    double worst = 0;
    for (size_t i = 0; i < 240000; ++i) worst = std::max(worst, std::fabs(s.l[i] - 0.5 * std::sin(2 * kPi * 480 * (double)i / 48000)));
    CHECK(worst < 1e-5);            // 480 Hz fits the loop exactly, so any seam would show
    r.call("track.remove", {{"id", "a"}});
    r.call("track.put", u);
    addFx(r, "u", "i", "impulse");
    addFx(r, "u", "d", "delay:333");
    r.play();
    auto h = hits(r.run(240000, {479, 1024}).l);
    // Beats 1 and 2.5 of every pass of two beats (48000 samples).
    CHECK(h.size() == 9);
    for (size_t i = 0; i < h.size(); ++i) CHECK((int64_t)h[i] == 24000 + (int64_t)(i / 2) * 48000 + (int64_t)(i % 2) * 36000 + 333);
}

TEST(no_note_hangs_or_doubles) {
    Rig r;
    json notes = json::array({note(0, 50, 60), note(1, 4, 61)});
    r.call("track.put", midiTrack("t", notes));
    addFx(r, "t", "f", "gate");
    r.play(2.5);                                 // enters the long note in the middle
    auto s = r.run(4800);
    NEAR(s.l[4000], 2, 1e-6);
    r.call("transport.locate", {{"beat", 1.5}});
    s = r.run(4800);
    NEAR(s.l[4000], 2, 1e-6);
    // Editing something else must not retrigger; deleting the note must stop it.
    notes.push_back(note(40, 1, 70));
    r.call("track.put", midiTrack("t", notes));
    s = r.run(4800);
    NEAR(s.l[0], 2, 1e-6); NEAR(s.l[4000], 2, 1e-6);
    notes.erase(0);
    r.call("track.put", midiTrack("t", notes));
    s = r.run(4800);
    NEAR(s.l[4000], 1, 1e-6);
    r.call("project.set", {{"tempo", json::array({{{"beat", 0}, {"bpm", 60}}})}});
    s = r.run(4800);
    NEAR(s.l[4000], 1, 1e-6);
    r.call("transport.stop");
    s = r.run(4800);
    NEAR(s.l[4000], 0, 1e-6);
    // Live notes: a tap within one block sounds, and nothing stays.
    r.call("live.note", {{"track", "t"}, {"on", true}, {"voice", 5}, {"key", 60}});
    r.call("live.note", {{"track", "t"}, {"on", false}, {"voice", 5}});
    s = r.run(960);
    NEAR(s.l[100], 1, 1e-6); NEAR(s.l[900], 0, 1e-6);
}

TEST(automation) {
    Rig r;
    json t = midiTrack("t", json::array({note(0, 100, 60)}));
    t["automation"] = json::array({{{"target", "vol"}, {"points", json::array({{0, 0, "linear"}, {2, -12, "hold"}, {4, -150, "hold"}, {6, 0, "hold"}})}}, {{"target", "fx:p:a:b"}, {"points", json::array({{0, 1, "hold"}, {8, 0.25, "hold"}})}}});
    r.call("track.put", t);
    addFx(r, "t", "g", "gate");
    addFx(r, "t", "p", "param");
    addFx(r, "t", "d", "delay:500");
    r.play();
    auto a = r.run(240000, {480});
    r.play();
    auto b = r.run(240000, {37, 1024, 200});
    CHECK(maxDiff(a.l, b.l, 2000) < 1e-6);         // independent of block size
    NEAR(a.l[500 + 60], 1, 0.02);
    NEAR(a.l[500 + 72000], 0.251189, 1e-4);        // held -12 dB
    NEAR(a.l[500 + 48000 * 5 / 2], 0, 1e-6);
    NEAR(a.l[500 + 144000 + 100], 1, 1e-5);        // the step is where the sound is, 500 samples late with it
    NEAR(a.l[500 + 144000 - 40], 0, 1e-5);
    NEAR(a.l[500 + 192000 + 100], 0.25, 1e-5);
    double jump = 0;
    for (size_t i = 2000; i < 50000; ++i) jump = std::max(jump, (double)std::fabs(a.l[i] - a.l[i - 1]));
    CHECK(jump < 1e-3);
}

TEST(level_changes_are_smooth) {
    Rig r;
    r.call("track.put", midiTrack("t", json::array({note(0, 100, 60)})));
    addFx(r, "t", "g", "gate");
    r.play();
    r.run(4800);
    double worst = 0;
    float last = 1;
    for (json p : {json{{"id", "t"}, {"vol", -40}}, json{{"id", "t"}, {"vol", 0}, {"pan", 1}}, json{{"id", "t"}, {"pan", 0}, {"mute", true}}, json{{"id", "t"}, {"mute", false}, {"width", 0}}}) {
        r.call("track.level", p);
        for (float v : r.run(2400).l) { worst = std::max(worst, (double)std::fabs(v - last)); last = v; }
    }
    CHECK(worst < 0.01);
}

TEST(solo_follows_routes) {
    Rig r;
    r.call("track.put", {{"id", "bus"}, {"kind", "bus"}});
    for (auto id : {"a", "b"}) {
        json t = midiTrack(id, json::array({note(0, 100, 60)}));
        if (*id == 'a') t["output"] = "bus";
        r.call("track.put", t);
        addFx(r, id, std::string("g") + id, "gate");
    }
    auto level = [&] { r.play(); return r.run(9600).l[9000]; };
    NEAR(level(), 2, 1e-5);
    r.call("track.level", {{"id", "a"}, {"solo", true}});
    NEAR(level(), 1, 1e-5);
    r.call("track.level", {{"id", "a"}, {"solo", false}});
    r.call("track.level", {{"id", "bus"}, {"solo", true}});
    NEAR(level(), 1, 1e-5);
}

TEST(routing_never_runs_in_circles) {
    Rig r;
    r.call("track.put", {{"id", "b"}, {"kind", "bus"}});
    json a = midiTrack("a", json::array({note(0, 100, 60)}));
    a["output"] = "b";
    CHECK(r.call("track.put", a)["warnings"].empty());
    json w = r.call("track.put", {{"id", "b"}, {"kind", "bus"}, {"output", "a"}, {"sends", json::array({{{"to", "b"}}, {{"to", "nowhere"}}})}})["warnings"];
    CHECK(w.size() == 3);
    addFx(r, "a", "g", "gate");
    r.play();
    CHECK(std::isfinite(r.run(9600).l[9000]));
    // A send with a side chain reaches the effect but not the sound.
    r.call("project.reset");
    r.call("track.put", {{"id", "d"}});
    json s = midiTrack("s", json::array({note(0, 100, 60)}));
    s["sends"] = json::array({{{"to", "d"}, {"level", 0}, {"pre", true}, {"sidechain", true}}});
    s["mute"] = true;
    r.call("track.put", s);
    addFx(r, "s", "g", "gate");
    r.play();
    NEAR(r.run(9600).l[9000], 0, 1e-6);
    addFx(r, "d", "x", "side");
    NEAR(r.run(9600).l[9000], 1, 1e-6);
}

TEST(clips) {
    Rig r;
    std::vector<float> x(48000);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(i + 1) / 48000;
    std::string f = tempFile("ramp.wav");
    writeWav(f, x, 48000);
    auto one = [&](json c) {
        c["id"] = "a"; c["kind"] = "audio"; c["file"] = f;
        json t = midiTrack("t", json::array());
        t["clips"] = json::array({c});
        CHECK(r.call("track.put", t)["warnings"].empty());
        r.play();
        return r.run(96000, {500}).l;
    };
    auto y = one({{"pos", 1}, {"len", 1}, {"offset", 0.25}});
    NEAR(y[23999], 0, 0); NEAR(y[24000], x[12000], 1e-7); NEAR(y[47999], x[35999], 1e-7); NEAR(y[48000], 0, 0);
    y = one({{"pos", 0}, {"len", 1}, {"offset", 0.25}, {"reverse", true}});
    NEAR(y[0], x[48000 - 12000 - 1], 1e-7); NEAR(y[100], x[48000 - 12000 - 101], 1e-7);
    y = one({{"pos", 0}, {"len", 4}, {"offset", 0.5}, {"loop", true}});
    NEAR(y[24000], x[24000], 1e-7); NEAR(y[24000 * 3 + 5], x[24005], 1e-7);
    y = one({{"pos", 0}, {"len", 4}, {"rate", 0.5}, {"gain", -6.0206}});
    NEAR(y[10000], x[5000] / 2, 1e-4); NEAR(y[90000], x[45000] / 2, 1e-4);
    y = one({{"pos", 0}, {"len", 2}, {"fadeIn", 1}, {"fadeOut", 1}});
    NEAR(y[0], 0, 1e-6); NEAR(y[12000], x[12000] * std::sin(kPi / 4), 1e-5); NEAR(y[47999], 0, 1e-3);
    json t = midiTrack("t", json::array());
    t["clips"] = json::array({{{"kind", "audio"}, {"file", "/no/such.wav"}, {"len", 4}}});
    CHECK(r.call("track.put", t)["warnings"].size() == 1);
}

TEST(resampling_is_clean) {
    // 44.1 kHz file on a 48 kHz device: a pure tone stays pure.
    Rig r;
    std::vector<float> x(44100 * 3);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)(0.7 * std::sin(2 * kPi * 5000 * (double)i / 44100));
    std::string f = tempFile("sine441.wav");
    writeWav(f, x, 44100);
    json t = midiTrack("t", json::array());
    t["clips"] = json::array({{{"kind", "audio"}, {"file", f}, {"len", 8}}});
    r.call("track.put", t);
    r.play();
    auto a = r.run(96000, {480});
    r.play();
    auto b = r.run(96000, {333, 64});
    CHECK(maxDiff(a.l, b.l, 200) < 1e-6);
    double e = 0;
    for (size_t i = 1000; i < 90000; ++i) { double d = a.l[i] - 0.7 * std::sin(2 * kPi * 5000 * (double)i / 48000); e += d * d; }
    e = 20 * std::log10(std::sqrt(e / 89000) / (0.7 / std::sqrt(2)));
    CHECK(e < -85);
}

TEST(streaming_long_files) {
    Rig r;
    r.e.useVirtualDevice(48000, false);     // pages come from the background thread
    std::vector<float> x(48000 * 40);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)std::sin((double)i * 0.05) * 0.5f;
    std::string f = tempFile("long.wav");
    writeWav(f, x, 48000);
    json t = midiTrack("t", json::array());
    t["clips"] = json::array({{{"kind", "audio"}, {"file", f}, {"len", 80}}});
    r.call("track.put", t);
    r.e.flush();
    r.play(10);
    double worst = 0;
    size_t at = 5 * 48000;
    for (int k = 0; k < 150; ++k) {
        auto s = r.run(4800);
        for (size_t i = 0; i < 4800; ++i, ++at) if (at > 5 * 48000 + 200) worst = std::max(worst, (double)std::fabs(s.l[i] - x[at]));
        std::this_thread::sleep_for(std::chrono::milliseconds(8));   // still twelve times real time
    }
    NEAR(worst, 0, 1e-6);
    CHECK(r.e.processor().starved() == 0);
}

TEST(render_equals_playback) {
    Rig r;
    json notes = json::array();
    for (int i = 0; i < 8; ++i) notes.push_back(note(i * 0.5, 0.45, 60 + i, 50 * (i % 3)));
    r.call("track.put", {{"id", "bus"}, {"kind", "bus"}, {"name", "Room"}});
    json t = midiTrack("t", notes);
    t["automation"] = json::array({{{"target", "pan"}, {"points", json::array({{0, -1, "smooth"}, {4, 1, "smooth"}})}}});
    t["sends"] = json::array({{{"to", "bus"}, {"level", -6}}});
    r.call("track.put", t);
    addFx(r, "t", "s", "soundfont", "builtin");
    addFx(r, "t", "l", "limiter", "builtin");
    addFx(r, "bus", "v", "reverb", "builtin");
    r.run(100);
    std::string f = tempFile("mix.wav");
    json d = r.render({{"file", f}, {"from", 0}, {"to", 4}, {"format", "wav32f"}, {"tail", 1}, {"stems", {"t", "bus"}}});
    CHECK(d["files"].size() == 3);
    std::vector<float> m, s1, s2;
    int ch; double sr; std::string err;
    CHECK(loadAudio(f, m, ch, sr, err) && ch == 2);
    CHECK(m.size() == 2 * 48000 * 3);
    int lat = (int)std::lround(r.call("device.status")["pluginLatencyMs"].get<double>() * 48);
    for (auto& e : {"s", "l", "v"}) { r.call("fx.remove", {{"fx", e}}); }
    addFx(r, "t", "s", "soundfont", "builtin");
    addFx(r, "t", "l", "limiter", "builtin");
    addFx(r, "bus", "v", "reverb", "builtin");
    r.play();
    auto p = r.run(96000 + lat, {480, 77});
    double worst = 0;
    for (size_t i = 200; i < 96000; ++i) worst = std::max(worst, (double)std::max(std::fabs(p.l[i + (size_t)lat] - m[2 * i]), std::fabs(p.r[i + (size_t)lat] - m[2 * i + 1])));
    CHECK(rms(m, 0, 96000) > 0.01);
    CHECK(worst < 2e-3);
    printf("  playback and render differ by at most %.1e\n", worst);
    // Stems add up to the mix.
    CHECK(loadAudio(d["files"][1]["file"], s1, ch, sr, err) && loadAudio(d["files"][2]["file"], s2, ch, sr, err));
    worst = 0;
    for (size_t i = 0; i < m.size(); ++i) worst = std::max(worst, (double)std::fabs(m[i] - s1[i] - s2[i]));
    CHECK(worst < 1e-5);
}

TEST(render_formats_and_normalising) {
    Rig r;
    r.call("track.put", midiTrack("t", json::array({note(0, 8, 57, 0, 0.7), note(0, 8, 64, 50, 0.7)})));
    addFx(r, "t", "s", "soundfont", "builtin");
    r.call("fx.preset", {{"fx", "s"}, {"index", 16}});
    for (std::string fmt : {"wav16", "wav24", "wav32f", "flac"}) {
        std::string f = tempFile("fmt." + std::string(fmt == "flac" ? "flac" : "wav"));
        json d = r.render({{"file", f}, {"from", 0}, {"to", 8}, {"format", fmt}, {"rate", 44100}, {"normalise", -20}});
        NEAR(d["lufs"].get<double>(), -20, 0.01);
        std::vector<float> x;
        int ch; double sr; std::string err;
        CHECK(loadAudio(f, x, ch, sr, err));
        CHECK(sr == 44100 && ch == 2 && x.size() >= 2 * 4 * 44100);
        LoudnessMeter m;
        m.prepare(sr);
        std::vector<float> a, b;
        for (size_t i = 0; i < x.size(); i += 2) { a.push_back(x[i]); b.push_back(x[i + 1]); }
        m.process(a.data(), b.data(), (int)a.size());
        NEAR(m.integrated(), -20, 0.05);
    }
    json d = r.render({{"file", tempFile("peak.wav")}, {"from", 0}, {"to", 8}, {"normalise", "peak"}, {"ceiling", -3}});
    NEAR(d["truePeak"].get<double>(), -3, 0.02);
    d = r.render({{"file", tempFile("loud.wav")}, {"from", 0}, {"to", 8}, {"normalise", -1}});
    CHECK(d["limited"].get<bool>() && d["truePeak"].get<double>() <= -0.99);
    CHECK(r.e.sampleRate() == 48000);
    CHECK(r.code("render.start", {{"file", "/no/such/dir/x.wav"}, {"from", 0}, {"to", 1}}) == "");
    json bad = r.waitEvent("render.failed");
    CHECK(!bad["e"].get<std::string>().empty());
}

TEST(broken_plugin_is_contained) {
    Rig r;
    r.call("track.put", midiTrack("t", json::array({note(0, 100, 60)})));
    addFx(r, "t", "g", "gate");
    addFx(r, "t", "n", "nan");
    r.play();
    for (float v : r.run(4800).l) CHECK(std::isfinite(v));
    CHECK(r.waitEvent("log")["fx"] == "n");
}

TEST(recording_midi) {
    Rig r;
    r.e.useVirtualDevice(48000, true, 0, 960, 0);      // 20 ms until the player hears it
    r.call("track.put", {{"id", "t"}, {"name", "Oud"}, {"arm", true}});
    addFx(r, "t", "g", "gate");
    CHECK(r.code("transport.play") == "");
    r.run(480);
    r.call("transport.stop");
    r.run(480);
    // One bar of count-in from beat 4, then two passes of a loop of four beats.
    r.call("project.set", {{"loop", {{"on", true}, {"start", 4}, {"end", 8}}}, {"a4", 443}});
    r.call("transport.record", {{"from", 4}, {"countInBars", 1}});
    r.run(480);
    CHECK(r.call("transport.status")["state"] == "countin");
    int64_t now = 480;
    auto until = [&](double beat, int pass) { int64_t f = std::llround(beat * 24000) + pass * 96000 + 960; if (f > now) { r.run(f - now, {480}); now = f; } };  // the count-in begins at 0
    auto live = [&](bool on, int voice, double key, double cents) { r.call("live.note", {{"track", "t"}, {"on", on}, {"voice", voice}, {"key", key}, {"cents", cents}, {"vel", 0.5}}); };
    until(3.97, 0); live(true, 1, 60, 50);              // a hair early: snapped to the bar
    until(5, 0); live(false, 1, 60, 50);
    until(6, 0); live(true, 2, 62, 0); r.call("live.bend", {{"track", "t"}, {"semitones", 1}});
    until(7.5, 0); r.call("live.bend", {{"track", "t"}, {"semitones", 0}}); live(true, 3, 64, -50);
    until(5, 1); live(false, 3, 64, -50); live(false, 2, 62, 0);
    until(6, 1); live(true, 4, 65, 0);
    until(7, 1);
    r.call("transport.stop");
    r.run(4800);
    json a = r.waitEvent("record.midi", 5), b = r.waitEvent("record.midi", 5);
    CHECK(a["track"] == "t" && a["pass"] == 0 && b["pass"] == 1);
    NEAR(a["start"].get<double>(), 4, 1e-6); NEAR(a["len"].get<double>(), 4, 1e-6);
    CHECK(a["notes"].size() == 3 && b["notes"].size() == 1);
    auto check = [&](const json& n, double p, double len, int key, double cents) {
        NEAR(n["p"].get<double>(), p, 0.03); NEAR(n["len"].get<double>(), len, 0.03);     // a block of 10 ms is 0.02 beats
        NEAR(n["key"].get<int>() * 100 + n["cents"].get<double>(), key * 100 + cents, 0.02);
        NEAR(n["vel"].get<double>(), 0.5, 1e-6);
    };
    if (a["notes"].size() == 3) { check(a["notes"][0], 0, 1, 60, 50); check(a["notes"][1], 2, 2, 62, 0); check(a["notes"][2], 3.5, 0.5, 64, -50); }
    if (b["notes"].size() == 1) check(b["notes"][0], 2, 1, 65, 0);
    CHECK(a["ccs"].size() == 2 && a["ccs"][0]["cc"] == 129);
    if (a["ccs"].size() == 2) NEAR(a["ccs"][0]["value"].get<double>(), 0.5, 1e-6);
}

TEST(count_in_before_the_very_beginning) {
    // The count-in to bar 1 lies before zero. Every length of block and count.
    for (int bars : {1, 2, 4})
        for (bool punch : {false, true}) {
            Rig r;
            r.e.useVirtualDevice(48000);
            r.call("track.put", midiTrack("t", json::array({note(0, 1, 60)})));
            r.call("track.put", {{"id", "m"}, {"name", "Oud"}, {"arm", true}});
            addFx(r, "t", "i", "impulse");
            r.call("fx.add", {{"track", "m"}, {"index", 0}, {"fx", "o"}, {"format", "builtin"}, {"uid", "pluck"}});
            r.call("project.set", {{"metronome", {{"on", true}, {"volume", 0}}}});
            r.e.flush();
            json p = {{"from", 0}, {"countInBars", bars}};
            if (punch) p["punch"] = {{"start", 1}, {"end", 3}};
            r.call("transport.record", p);
            const int64_t in = bars * 96000;
            auto a = r.run(in - 4800, {480, 333, 1024, 7});
            CHECK(r.call("transport.status")["state"] == "countin" && maxDiff(a.l, std::vector<float>(a.l.size())) == 0);
            auto b = r.run(4800 + 48000, {480, 333, 1024, 7});
            auto h = hits(b.l);
            CHECK(!h.empty() && h[0] == 4800);              // bar 1 begins exactly after the count
            CHECK(r.call("transport.status")["state"] == "recording");
            r.call("live.note", {{"track", "m"}, {"on", true}, {"voice", 1}, {"key", 62}, {"cents", -50}, {"vel", 0.7}});
            r.run(12000);
            r.call("live.note", {{"track", "m"}, {"on", false}, {"voice", 1}, {"key", 62}});
            r.run(24000);
            r.call("transport.stop");
            r.run(4800);
            json e = r.waitEvent("record.midi", 5);
            CHECK(e["notes"].size() == 1);
            NEAR(e["start"].get<double>() + e["notes"][0]["p"].get<double>(), 2, 0.05);
        }
}

TEST(recording_audio_lines_up) {
    // The "room" plays the engine's own output back into its input after the
    // round trip the device reports. The recording must equal the original.
    Rig r;
    const int out = 960, in = 480, trip = out + in;
    r.e.useVirtualDevice(48000, true, 2, out, in);
    json notes = json::array();
    for (int i = 0; i < 40; ++i) notes.push_back(note(i * 0.37, 0.1, 60, 0, 0.5));
    r.call("track.put", midiTrack("click", notes));
    addFx(r, "click", "i", "impulse");
    addFx(r, "click", "d", "delay:300");
    r.call("track.put", {{"id", "mic"}, {"name", "Mi/c"}, {"arm", true}, {"input", {{"kind", "audio"}, {"channel", 0}}}});
    r.call("track.put", {{"id", "mic2"}, {"name", "Right"}, {"arm", true}, {"input", {{"kind", "audio"}, {"channel", 2}}}});
    std::vector<float> room(48000 * 12, 0.0f);
    size_t at = 0;
    auto run = [&](int64_t n) {
        for (int64_t done = 0; done < n;) {
            int b = (int)std::min<int64_t>(n - done, 441);
            std::vector<float> l((size_t)b), rr((size_t)b), half(room.begin() + (long)at, room.begin() + (long)at + b);
            for (auto& v : half) v *= 0.5f;
            const float* i[2] = {&room[at], half.data()};
            r.e.processor().process(i, 2, l.data(), rr.data(), b);
            for (int k = 0; k < b; ++k) room[at + (size_t)k + (size_t)trip] = l[(size_t)k];
            at += (size_t)b; done += b;
            r.e.idle();
        }
    };
    std::string dir = tempFile("takes");
    r.call("transport.record", {{"from", 0}, {"dir", dir}, {"punch", {{"start", 1}, {"end", 5}}}});
    run(48000 * 4);
    r.call("transport.stop");
    run(48000);
    for (int ch = 0; ch < 2; ++ch) {
        json a = r.waitEvent("record.audio", 5);
        CHECK(a["track"] == (ch ? "mic2" : "mic"));
        NEAR(a["start"].get<double>(), 1, 1e-6); NEAR(a["beats"].get<double>(), 4, 1e-6);
        std::vector<float> x;
        int c; double sr; std::string err;
        CHECK(loadAudio(a["file"], x, c, sr, err) && c == (ch ? 1 : 2));
        size_t off = (size_t)std::llround(a["offset"].get<double>() * 48000), hit = 0;
        CHECK(off == (size_t)trip + 300 && x.size() / (size_t)c == off + 96000);
        for (int i = 0; i < 40; ++i) {
            int64_t f = std::llround(i * 0.37 * 24000) - 24000;
            if (f < 0 || f >= 96000) continue;
            ++hit;
            NEAR(x[(off + (size_t)f) * (size_t)c], ch ? 0.25 : 0.5, 1e-5);
        }
        CHECK(hit == 11);
    }
}

TEST(edits_while_playing) {
    // One thread is the sound card, this one edits as fast as it can.
    Rig r(48000, 2);
    r.e.useVirtualDevice(48000, false);
    r.e.processor().forceWorkers(true);
    std::vector<float> x(48000 * 6);
    for (size_t i = 0; i < x.size(); ++i) x[i] = (float)std::sin((double)i * 0.03) * 0.3f;
    std::string f = tempFile("edit.wav");
    writeWav(f, x, 44100);
    r.call("track.put", {{"id", "bus"}, {"kind", "bus"}});
    const char* ids[] = {"a", "b", "c", "d"};
    const char* inst[] = {"soundfont", "pluck", "analog", "percussion"};
    const char* fxs[] = {"eq", "compressor", "limiter", "reverb", "delay", "chorus", "pitchshift", "saturator", "gate", "phaser", "flanger", "stereo", "tuner"};
    Rng g;
    auto make = [&](int k) {
        json notes = json::array();
        for (int i = 0; i < 40; ++i) notes.push_back(note((g.next() % 160) * 0.1, 0.3 + (g.next() % 20) * 0.1, 40 + g.next() % 40, g.next() % 2 * 50, 0.6));
        json t = midiTrack(ids[k], notes);
        if (g.next() % 2) t["clips"].push_back({{"id", "w"}, {"kind", "audio"}, {"file", f}, {"pos", g.next() % 8}, {"len", 3}, {"loop", true}, {"reverse", g.next() % 2 == 0}, {"rate", 1.3}});
        if (g.next() % 2) t["output"] = "bus";
        if (g.next() % 2) t["sends"] = json::array({{{"to", ids[g.next() % 4]}, {"level", -6}, {"pre", g.next() % 2 == 0}}});
        t["automation"] = json::array({{{"target", "vol"}, {"points", json::array({json::array({0, -20, "smooth"}), json::array({8, 0, "linear"})})}}});
        return t;
    };
    for (int k = 0; k < 4; ++k) { r.call("track.put", make(k)); addFx(r, ids[k], std::string("i") + ids[k], inst[k], "builtin"); }
    std::atomic<bool> stop{false}, bad{false};
    std::atomic<long> blocks{0};
    std::thread card([&] {
        std::vector<float> a(700), b(700);
        Rng q;
        while (!stop) {
            int n = 1 + (int)(q.next() % 700);
            r.e.processor().process(nullptr, 0, a.data(), b.data(), n);
            for (int i = 0; i < n; ++i) if (!std::isfinite(a[(size_t)i])) bad = true;
            ++blocks;
            if (blocks % 8 == 0) std::this_thread::sleep_for(std::chrono::microseconds(200));
        }
    });
    r.call("project.set", {{"loop", {{"on", true}, {"start", 2}, {"end", 6}}}, {"metronome", {{"on", true}}}});
    r.play();
    long before = gAudioAllocs;
#if defined(__SANITIZE_THREAD__) || defined(__SANITIZE_ADDRESS__)
    const int rounds = 400;
#else
    const int rounds = 1500;
#endif
    int nfx = 0;
    std::vector<std::string> live;
    for (int i = 0; i < rounds; ++i) {
        int k = (int)(g.next() % 4);
        switch (g.next() % 12) {
        case 0: case 1: r.call("track.put", make(k)); break;
        case 2: r.call("track.level", {{"id", ids[k]}, {"vol", -(double)(g.next() % 20)}, {"pan", 0.3}, {"solo", g.next() % 5 == 0}}); break;
        case 3: if (live.size() < 8) { live.push_back("x" + std::to_string(nfx++)); addFx(r, ids[k], live.back(), fxs[g.next() % 13], "builtin"); } break;
        case 4: if (!live.empty()) { r.call("fx.remove", {{"fx", live.back()}}); live.pop_back(); } break;
        case 5: if (!live.empty()) { json p = r.call("fx.params", {{"fx", live[0]}})["params"]; json q = p[g.next() % p.size()]; r.call("fx.param", {{"fx", live[0]}, {"param", q["id"]}, {"value", g.unipolar()}}); } break;
        case 6: r.call("transport.locate", {{"beat", g.next() % 10}}); break;
        case 7: r.call("project.set", {{"tempo", json::array({{{"beat", 0}, {"bpm", 80 + g.next() % 80}}})}}); break;
        case 8: r.e.fastLive("live.note", {{"track", ids[k]}, {"on", g.next() % 2 == 0}, {"voice", g.next() % 6}, {"key", 60}}); break;
        case 9: r.call("meter.get"); r.call("transport.status"); break;
        case 10: if (!live.empty()) r.call("fx.bypass", {{"fx", live[0]}, {"on", g.next() % 2 == 0}}); break;
        case 11: if (g.next() % 8 == 0) r.call("live.panic"); else r.call("fx.preset", {{"fx", std::string("i") + ids[k]}, {"index", g.next() % 4}}); break;
        }
        r.e.idle();
        if (g.next() % 4 == 0) std::this_thread::sleep_for(std::chrono::microseconds(300));
    }
    r.call("transport.stop");
    r.call("live.panic");
    for (int i = 0; i < 50; ++i) { r.e.idle(); std::this_thread::sleep_for(std::chrono::milliseconds(2)); }
    stop = true;
    card.join();
    CHECK(!bad);
    CHECK(gAudioAllocs == before);
    printf("  %ld blocks under %d edits\n", blocks.load(), rounds);
}

TEST(worker_threads_change_nothing) {
    auto make = [](int workers) {
        Rig r(48000, workers);
        r.e.processor().forceWorkers(workers > 0);
        r.call("track.put", {{"id", "bus"}, {"kind", "bus"}});
        for (int k = 0; k < 6; ++k) {
            json t = midiTrack("t" + std::to_string(k), json::array({note(0.1 * k, 3, 50 + 3 * k, 50), note(2, 1, 60 + k)}));
            if (k % 2) t["output"] = "bus";
            r.call("track.put", t);
            addFx(r, "t" + std::to_string(k), "f" + std::to_string(k), "soundfont", "builtin");
        }
        addFx(r, "bus", "rev", "reverb", "builtin");
        r.play();
        return r.run(96000, {480, 64}).l;
    };
    CHECK(maxDiff(make(0), make(3)) == 0);
}

TEST(malformed_requests) {
    Rig r;
    r.call("track.put", midiTrack("t", json::array({note(0, 1, 60)})));
    addFx(r, "t", "s", "eq", "builtin");
    const char* methods[] = {"device.status", "project.set", "track.put", "track.remove", "track.order", "track.level", "fx.add", "fx.remove", "fx.move", "fx.bypass", "fx.params", "fx.param",
        "fx.tuning", "fx.presets", "fx.preset", "fx.state", "fx.file", "fx.editor", "fx.meter", "transport.play", "transport.stop", "transport.pause", "transport.locate", "transport.record", "transport.status",
        "live.note", "live.bend", "live.cc", "live.panic", "meter.get", "file.info", "file.peaks", "file.analyse", "nonsense", "", "render.cancel"};
    const char* keys[] = {"id", "track", "fx", "index", "value", "text", "tempo", "meter", "loop", "metronome", "a4", "clips", "automation", "sends", "output", "vol", "pan", "desc", "state", "data", "param", "from", "beat",
        "count", "find", "on", "voice", "key", "cents", "vel", "file", "ids", "tracks", "punch", "countInBars", "notes", "points", "route", "force", "to"};
    std::vector<json> values = {nullptr, true, -1, 1e300, 3.7, "", "t", "s", "fx:s:lowDb", json::array(), json::object(), json::array({1, "x", nullptr, json::array({1, 2, 3})}),
        json::array({{{"kind", "midi"}, {"len", 1e12}, {"loop", true}, {"notes", json::array({{{"p", -1e9}, {"len", 1e9}, {"key", 1e9}, {"vel", -4}}, 5})}}, {{"kind", "audio"}, {"len", "x"}}}),
        json::array({{{"target", "vol"}, {"points", json::array({json::array({1e9, -1e9, "?"}), json::array({0}), 4})}}}), {{"on", true}, {"start", 5}, {"end", 5}}, {{"start", "x"}, {"end", -1}}};
    Rng g;
    int fine = 0;
    for (int i = 0; i < 6000; ++i) {
        json p = json::object();
        for (int k = 0; k < (int)(g.next() % 6); ++k) p[keys[g.next() % (sizeof keys / sizeof *keys)]] = values[g.next() % values.size()];
        const char* m = methods[g.next() % (sizeof methods / sizeof *methods)];
        if (r.code(m, i % 50 ? p : values[g.next() % values.size()]).empty()) ++fine;
        if (i % 20 == 0) for (float v : r.run(100).l) if (!std::isfinite(v)) { CHECK(!"finite"); return; }
    }
    CHECK(fine > 100);
    r.call("project.reset");
    r.call("track.put", midiTrack("t", json::array({note(0, 1, 60)})));
}

TEST(big_project_syncs_quickly) {
    Rig r;
    Rng g;
    std::vector<std::string> lines;
    size_t bytes = 0;
    for (int t = 0; t < 40; ++t) {
        json notes = json::array();
        for (int i = 0; i < 10000; ++i) notes.push_back(note(i * 0.72, 0.5, 40 + g.next() % 40, 50 * (g.next() % 2), 0.7));
        lines.push_back(json(midiTrack("t" + std::to_string(t), notes, 7300)).dump());
        bytes += lines.back().size();
    }
    int64_t t0 = nowNs();
    for (auto& l : lines) r.call("track.put", json::parse(l));
    r.e.flush();
    double all = (double)(nowNs() - t0) * 1e-9;
    t0 = nowNs();
    r.call("track.put", json::parse(lines[3]));
    r.e.flush();
    double one = (double)(nowNs() - t0) * 1e-9;
    t0 = nowNs();
    r.call("project.set", {{"tempo", json::array({{{"beat", 0}, {"bpm", 121}}})}});
    r.e.flush();
    double tempo = (double)(nowNs() - t0) * 1e-9;
    printf("  400000 notes (%.0f MB): %.2f s, one track again %.3f s, new tempo %.3f s\n", bytes / 1e6, all, one, tempo);
#if !defined(__SANITIZE_ADDRESS__) && !defined(__SANITIZE_THREAD__)
    CHECK(all < 8 && one < 0.3 && tempo < 1.5);
#endif
}

TEST(preset_change_during_render_keeps_the_note) {
    Rig r;
    r.call("track.put", midiTrack("t", json::array({note(0, 30, 60)})));
    addFx(r, "t", "s", "soundfont", "builtin");
    r.call("fx.preset", {{"fx", "s"}, {"index", 16}});
    std::string f = tempFile("preset.wav");
    r.call("render.start", {{"file", f}, {"from", 0}, {"to", 30}, {"format", "wav32f"}});
    for (int i = 0; i < 40; ++i) { r.call("fx.preset", {{"fx", "s"}, {"index", 17 + i % 3}}); r.call("fx.presets", {{"fx", "s"}}); std::this_thread::sleep_for(std::chrono::milliseconds(1)); }
    CHECK(r.waitEvent("render.done")["job"].get<int>() > 0);
    std::vector<float> x;
    int ch; double sr; std::string err;
    CHECK(loadAudio(f, x, ch, sr, err));
    for (int s = 0; s < 14; ++s) CHECK(rms(x, (size_t)s * 96000, (size_t)(s + 1) * 96000) > 0.003);
}
