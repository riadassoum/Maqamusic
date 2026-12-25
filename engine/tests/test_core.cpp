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
    r.call("track.put", {{"id", "t"}, {"name", "Oud"}, {"arm", true}});
    addFx(r, "t", "g", "gate");
    CHECK(r.code("transport.record") == "no_device");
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
