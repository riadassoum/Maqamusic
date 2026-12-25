#include "engine.h"
#include "sourcemark.h"
#include <cstring>
#include "dsp/builtin.h"
#include "dsp/liveboard.h"
#include "hostglue.h"
#include "recorder.h"
#include "render.h"
#include "streamer.h"

namespace mq {

// ---- readers ---------------------------------------------------------------

const json& jget(const json& j, const char* key) {
    static const json null;
    if (!j.is_object()) return null;
    auto it = j.find(key);
    return it == j.end() ? null : *it;
}
double jnum(const json& j, const char* key, double def) {
    const json& v = jget(j, key);
    double d = def;
    if (v.is_number()) d = v.get<double>();
    else if (v.is_boolean()) d = v.get<bool>() ? 1 : 0;
    return std::isfinite(d) ? clamp(d, -1e15, 1e15) : def;
}
static int jint(const json& j, const char* key, int def) { return (int)clamp(jnum(j, key, def), -2147483647.0, 2147483647.0); }
bool jbool(const json& j, const char* key, bool def) {
    const json& v = jget(j, key);
    if (v.is_boolean()) return v.get<bool>();
    if (v.is_number()) return v.get<double>() != 0;
    return def;
}
std::string jstr(const json& j, const char* key, const std::string& def) {
    const json& v = jget(j, key);
    if (v.is_string()) return v.get<std::string>();
    if (v.is_number_integer()) return std::to_string(v.get<long long>());
    return def;
}
// Velocities and controllers are 0..1; bigger numbers are taken as MIDI.
static float unit(double v) { return (float)clamp(v > 1 ? v / 127 : v, 0.0, 1.0); }

std::string b64encode(const std::vector<uint8_t>& d) {
    static const char* t = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string s;
    s.reserve(d.size() * 4 / 3 + 4);
    for (size_t i = 0; i < d.size(); i += 3) {
        uint32_t v = (uint32_t)d[i] << 16 | (i + 1 < d.size() ? (uint32_t)d[i + 1] << 8 : 0) | (i + 2 < d.size() ? d[i + 2] : 0);
        s += t[v >> 18]; s += t[(v >> 12) & 63];
        s += i + 1 < d.size() ? t[(v >> 6) & 63] : '=';
        s += i + 2 < d.size() ? t[v & 63] : '=';
    }
    return s;
}
bool b64decode(const std::string& s, std::vector<uint8_t>& d) {
    d.clear();
    uint32_t acc = 0; int n = 0;
    for (char c : s) {
        int v = c >= 'A' && c <= 'Z' ? c - 'A' : c >= 'a' && c <= 'z' ? c - 'a' + 26 : c >= '0' && c <= '9' ? c - '0' + 52 : c == '+' || c == '-' ? 62 : c == '/' || c == '_' ? 63 : -1;
        if (v < 0) { if (c == '=' || c == '\n' || c == '\r' || c == ' ') continue; return false; }
        acc = acc << 6 | (uint32_t)v;
        if ((n += 6) >= 8) { n -= 8; d.push_back((uint8_t)(acc >> n)); }
    }
    return true;
}

json descToJson(const PluginDesc& d) {
    return {{"format", d.format}, {"path", d.path}, {"uid", d.uid}, {"name", d.name}, {"vendor", d.vendor}, {"version", d.version}, {"category", d.category},
            {"instrument", d.instrument}, {"effect", d.effect}, {"bits", d.bits}, {"tuning", d.tuning}, {"tuningVerified", d.tuningVerified}, {"bendRange", d.bendRange}};
}
PluginDesc descFromJson(const json& j) {
    PluginDesc d;
    d.format = jstr(j, "format"); d.path = jstr(j, "path"); d.uid = jstr(j, "uid"); d.name = jstr(j, "name"); d.vendor = jstr(j, "vendor");
    d.version = jstr(j, "version"); d.category = jstr(j, "category"); d.instrument = jbool(j, "instrument", false); d.effect = jbool(j, "effect", false);
    d.bits = jint(j, "bits", 0); d.tuning = jstr(j, "tuning"); d.tuningVerified = jbool(j, "tuningVerified", false); d.bendRange = jnum(j, "bendRange", 2);
    return d;
}

// ---- life ------------------------------------------------------------------

Engine::Engine(Emit emit, int workers) : emit_(std::move(emit)) {
    if (workers < 0) workers = clamp((int)std::thread::hardware_concurrency() - 1, 0, 3);
    proc_ = std::make_unique<Processor>(workers);
    proc_->loudness.prepare(rate_);
    board_ = std::make_unique<LiveBoard>();
    dev_ = std::make_unique<Device>();
    stream_ = std::make_unique<Streamer>(*proc_);
    rec_ = std::make_unique<Recorder>(*proc_);
    stretcher_ = std::make_unique<Stretcher>();
    glue_ = std::make_unique<HostGlue>();
    glue_->init(emit_);
    projectReset({});
    flush();
}
Engine::~Engine() {
    render_.reset();
    dev_->close();
    proc_->suspend(true);
    rec_.reset();
    stream_.reset();
    for (auto& f : fx_) if (f.second->editorOpen) f.second->rt->plug->closeEditor();
    tracks_.clear();
    fx_.clear();
    proc_.reset();
    glue_.reset();
}

const std::unordered_map<std::string, Engine::Handler>& Engine::table() {
    static const std::unordered_map<std::string, Handler> t = {
        {"engine.hello", &Engine::hello}, {"engine.quit", &Engine::quit},
        {"device.list", &Engine::deviceList}, {"device.open", &Engine::deviceOpen}, {"device.close", &Engine::deviceClose}, {"device.status", &Engine::deviceStatus},
        {"plugin.scan", &Engine::pluginScan}, {"plugin.scan.cancel", &Engine::pluginScanCancel}, {"plugin.builtins", &Engine::pluginBuiltins},
        {"project.reset", &Engine::projectReset}, {"project.set", &Engine::projectSet},
        {"track.put", &Engine::trackPut}, {"track.remove", &Engine::trackRemove}, {"track.order", &Engine::trackOrder}, {"track.level", &Engine::trackLevel},
        {"fx.add", &Engine::fxAdd}, {"fx.remove", &Engine::fxRemove}, {"fx.move", &Engine::fxMove}, {"fx.bypass", &Engine::fxBypass},
        {"fx.params", &Engine::fxParams}, {"fx.param", &Engine::fxParam}, {"fx.tuning", &Engine::fxTuning}, {"fx.presets", &Engine::fxPresets}, {"fx.preset", &Engine::fxPreset},
        {"fx.state", &Engine::fxState}, {"fx.file", &Engine::fxFile}, {"fx.editor", &Engine::fxEditor}, {"fx.meter", &Engine::fxMeter},
        {"transport.play", &Engine::play}, {"transport.stop", &Engine::stop}, {"transport.pause", &Engine::pause}, {"transport.locate", &Engine::locate},
        {"transport.record", &Engine::record}, {"transport.status", &Engine::status},
        {"live.note", &Engine::liveNote}, {"live.bend", &Engine::liveBend}, {"live.cc", &Engine::liveCc}, {"live.panic", &Engine::livePanic}, {"live.board", &Engine::liveBoard},
        {"meter.get", &Engine::meterGet}, {"meter.reset", &Engine::meterReset},
        {"render.start", &Engine::renderStart}, {"render.cancel", &Engine::renderCancel},
        {"file.info", &Engine::fileInfo}, {"file.peaks", &Engine::filePeaks}, {"file.analyse", &Engine::fileAnalyse},
    };
    return t;
}
json Engine::call(const std::string& m, const json& p) {
    auto it = table().find(m);
    if (it == table().end()) throw ApiError{"unknown_method", "The engine has no command called " + m + "."};
    static const json empty = json::object();
    if (!p.is_null() && !p.is_object()) throw ApiError{"bad_params", "The parameters must be an object."};
    return (this->*it->second)(p.is_null() ? empty : p);
}

json Engine::hello(const json&) {
    json formats = json::array({"builtin"});
    for (auto& f : glue_->formats()) formats.push_back(f);
#ifdef _WIN32
    const char* os = "windows";
#else
    const char* os = "linux";
#endif
    return {{"version", "4.0"}, {"source", sourceMark()}, {"protocol", 1}, {"bits", (int)sizeof(void*) * 8}, {"os", os}, {"formats", formats}};
}
json Engine::quit(const json&) { quit_ = true; return json::object(); }

// ---- device ----------------------------------------------------------------

json Engine::deviceList(const json&) {
    json types = json::array();
    auto conv = [](const std::vector<DeviceEntry>& v) {
        json a = json::array();
        for (auto& e : v) a.push_back({{"id", e.id}, {"name", e.name}, {"default", e.isDefault}});
        return a;
    };
    for (auto& t : dev_->list()) types.push_back({{"type", t.type}, {"outputs", conv(t.outputs)}, {"inputs", conv(t.inputs)}});
    return {{"types", types}};
}

bool Engine::prepareAll(double rate, std::string& err) {
    bool ok = true;
    for (auto& f : fx_) {
        std::string e;
        IPlugin& p = *f.second->rt->plug;
        p.release();
        if (!p.prepare(rate, kMaxBlock, e)) {
            // One plug-in that refuses a sample rate must not silence the rest.
            f.second->rt->dead = true;
            err = e;
            ok = false;
        } else if (!f.second->crashed) {
            f.second->rt->dead = false;
        }
        f.second->latency = p.latency();
    }
    return ok;
}
// Everything measured in samples changes with the rate; the callback is not
// running or suspended while this happens.
void Engine::setRate(int rate, int outLat, int inLat) {
    double beat = stopBeat_;
    if (rate != (int)rate_) {
        proc_->suspend(true);
        rate_ = rate;
        std::string err;
        prepareAll(rate_, err);
        proc_->loudness.prepare(rate_);
        for (auto& t : tracks_) { t->seq.reset(); t->clanes.reset(); t->rt = std::make_shared<TrackRt>(); t->rt->id = t->id; t->rt->uid = nextUid_++; applyLevels(*t); }
        edges_.clear();
        ++tempoGen_;
        dirty_ = true;
        flush();
        proc_->suspend(false);
    }
    proc_->setLatency(outLat, inLat);
    Command c;
    c.type = Command::Stop;
    c.pos = frameOf(beat);
    proc_->send(c);
}
void Engine::useVirtualDevice(int rate, bool atOnce, int inputs, int outLat, int inLat) {
    virtual_ = true;
    virtualInputs_ = inputs;
    setRate(rate, outLat, inLat);
    proc_->setOffline(atOnce);
}

json Engine::deviceOpen(const json& p) {
    requireIdle();
    DeviceRequest rq;
    rq.type = jstr(p, "type");
    rq.output = jstr(p, "output");
    rq.input = jstr(p, "input");
    rq.wantInput = !rq.input.empty();
    rq.rate = clamp(jint(p, "rate", 0), 0, 384000);
    if (rq.rate && rq.rate < 8000) rq.rate = 8000;
    rq.block = clamp(jint(p, "block", 0), 0, 8192);
    rq.exclusive = jbool(p, "exclusive", false);
    rq.queueMs = clamp(jnum(p, "queue", -1), -1.0, 100.0);
    rq.adaptive = jbool(p, "adaptive", true);
    rq.raw = jbool(p, "raw", false);
    rq.classic = jbool(p, "classic", false);
    if (rec_->active()) stop({});
    if (dev_->info().open && proc_->state() != PlayState::Stopped) stopBeat_ = beatOf(proc_->heardPosition());
    dev_->close();
    readRecorded();
    retries_ = 0;
    reopen_ = false;
    std::string err;
    if (!openDevice(rq, err)) throw ApiError{"device_failed", err};
    return deviceStatus({});
}
bool Engine::openDevice(const DeviceRequest& rq, std::string& err) {
    if (!dev_->open(rq, [this](const float* const* in, int ch, float* l, float* r, int n) { proc_->process(in, ch, l, r, n); board_->mix(l, r, n); }, err)) return false;
    const DeviceInfo& i = dev_->info();
    virtual_ = false;
    proc_->setOffline(false);
    board_->prepare(i.rate);
    setRate(i.rate, i.outLatency, i.inLatency);
    flush();
    return dev_->start(err);
}
json Engine::deviceClose(const json&) {
    requireIdle();
    if (rec_->active()) stop({});
    if (proc_->state() != PlayState::Stopped) stopBeat_ = beatOf(proc_->heardPosition());
    dev_->close();
    readRecorded();
    return json::object();
}
json Engine::deviceStatus(const json&) {
    const DeviceInfo& i = dev_->info();
    json r = {{"open", i.open}, {"rate", i.open ? i.rate : (int)rate_}, {"block", i.block}, {"latencyMs", i.open ? 1000.0 * i.outLatency / i.rate : 0.0},
              {"inputLatencyMs", i.open ? 1000.0 * i.inLatency / i.rate : 0.0}, {"cpu", 100.0 * proc_->load()}, {"xruns", dev_->xruns()}, {"starved", proc_->starved()},
              {"type", i.type}, {"name", i.name}, {"input", i.inputName}, {"inputs", i.inputChannels}, {"exclusive", i.exclusive}, {"path", i.path},
              {"id", i.id}, {"minBlock", i.minBlock}, {"maxBlock", i.maxBlock}, {"buffer", i.buffer}, {"raw", i.raw}, {"adaptive", i.adaptive}, {"proAudio", i.proAudio},
              {"afterMs", i.afterMs}, {"measuredMs", dev_->measuredMs()}, {"wakeMaxMs", dev_->worstWakeMs()},
              {"pluginLatencyMs", proc_->snapshot() ? 1000.0 * proc_->snapshot()->latency / rate_ : 0.0}};
    return r;
}
void Engine::checkDevice() {
    bool moved = false;
    switch (dev_->poll(moved)) {
    case Device::Poll::Nothing: break;
    case Device::Poll::Tuned: {
        proc_->setLatency(dev_->info().outLatency, dev_->info().inLatency);
        json e = deviceStatus({});
        e["ev"] = "device.tuned";
        emit_(e);
        break;
    }
    case Device::Poll::Reopen: {
        if (render_) break;
        if (proc_->state() != PlayState::Stopped) stopBeat_ = beatOf(proc_->heardPosition());
        DeviceRequest rq = dev_->request();
        dev_->close();
        std::string err;
        if (openDevice(rq, err)) {
            json e = deviceStatus({});
            e["ev"] = moved ? "device.changed" : "device.tuned";
            emit_(e);
        } else {
            emit_({{"ev", "device.lost"}, {"name", ""}});
            reopen_ = true;
            retries_ = 0;
            retryAt_ = nowNs() + 300000000;
        }
        break;
    }
    }
    if (dev_->takeRerouted()) emit_({{"ev", "device.changed"}, {"name", dev_->info().name}});
    if (dev_->info().open && dev_->lost()) {
        if (proc_->state() != PlayState::Stopped) stopBeat_ = beatOf(proc_->heardPosition());
        std::string name = dev_->info().name;
        dev_->close();
        readRecorded();
        emit_({{"ev", "device.lost"}, {"name", name}});
        reopen_ = true;
        retries_ = 0;
        retryAt_ = nowNs() + 300000000;
    }
    if (!reopen_ || nowNs() < retryAt_ || render_) return;
    // First the same device, then whatever the system now calls the default;
    // never exclusively, because nobody asked for that on another device.
    DeviceRequest rq = dev_->request();
    if (retries_ >= 2) { rq.output.clear(); rq.exclusive = false; rq.block = 0; rq.rate = 0; }
    if (retries_ >= 4) { rq.wantInput = false; rq.input.clear(); }
    std::string err;
    bool ok = openDevice(rq, err);
    if (ok) {
        reopen_ = false;
        json e = deviceStatus({});
        e["ev"] = "device.recovered";
        emit_(e);
    } else {
        ++retries_;
        retryAt_ = nowNs() + std::min(5, retries_) * 1000000000ll;
    }
}

// ---- plug-in lists -----------------------------------------------------------

json Engine::pluginBuiltins(const json&) {
    json a = json::array();
    for (auto& d : builtinList()) a.push_back(descToJson(d));
    return {{"plugins", a}};
}
json Engine::pluginScan(const json& p) {
    std::vector<std::string> paths;
    for (auto& s : jget(p, "paths")) if (s.is_string()) paths.push_back(s.get<std::string>());
    std::string err;
    int job = nextJob_++;
    if (!glue_->scan(job, paths, jbool(p, "rescan", false), jstr(p, "cache"), err)) throw ApiError{"scan_failed", err};
    return {{"job", job}};
}
json Engine::pluginScanCancel(const json&) { glue_->cancelScan(); return json::object(); }

// ---- project -----------------------------------------------------------------

void Engine::ensureMaster() {
    for (auto& t : tracks_) if (t->id == "master") return;
    auto t = std::make_unique<TrackDef>();
    t->id = "master"; t->name = "Master"; t->kind = "master"; t->output = "";
    t->rt = std::make_shared<TrackRt>();
    t->rt->id = t->id;
    t->rt->uid = nextUid_++;
    tracks_.push_back(std::move(t));
}
json Engine::projectReset(const json&) {
    requireIdle();
    if (proc_->state() != PlayState::Stopped) stop({});
    readRecorded();
    for (auto& f : fx_) if (f.second->editorOpen) f.second->rt->plug->closeEditor();
    tracks_.clear();
    fx_.clear();
    edges_.clear();
    sources_.clear();
    tempoDef_ = {{0, 120}};
    meterDef_ = {{0, 4, 4}};
    tempo_.set(tempoDef_, meterDef_);
    ++tempoGen_;
    loopOn_ = false; loopStart_ = loopEnd_ = 0; a4_ = 440; tune_ = 0;
    metro_ = Metronome{};
    metro_.volume = 0.3f;
    stopBeat_ = 0;
    ensureMaster();
    { std::lock_guard<std::mutex> g(liveMutex_); liveTracks_.clear(); }
    Command c;
    c.type = Command::Stop;
    proc_->send(c);
    touch();
    return json::object();
}
json Engine::projectSet(const json& p) {
    bool time = false;
    const json& t = jget(p, "tempo");
    if (t.is_array()) {
        tempoDef_.clear();
        for (auto& e : t) tempoDef_.push_back({jnum(e, "beat", 0), jnum(e, "bpm", 120)});
        time = true;
    }
    const json& m = jget(p, "meter");
    if (m.is_array()) {
        meterDef_.clear();
        for (auto& e : m) meterDef_.push_back({jnum(e, "beat", 0), jint(e, "num", 4), jint(e, "den", 4)});
        time = true;
    }
    if (time) {
        TempoMap n;
        n.set(tempoDef_, meterDef_);
        auto same = [&] {
            auto &a = n.tempo(), &b = tempo_.tempo();
            if (a.size() != b.size()) return false;
            for (size_t i = 0; i < a.size(); ++i) if (a[i].beat != b[i].beat || a[i].bpm != b[i].bpm) return false;
            return true;
        };
        // Bars do not move sound; only a new tempo needs everything recompiled.
        if (!same()) {
            ++tempoGen_;
            for (auto& k : tracks_) { k->seq.reset(); k->clanes.reset(); }
        }
        tempo_ = n;
    }
    const json& l = jget(p, "loop");
    if (l.is_object()) {
        loopOn_ = jbool(l, "on", loopOn_);
        loopStart_ = std::max(0.0, jnum(l, "start", loopStart_));
        loopEnd_ = jnum(l, "end", loopEnd_);
    }
    const json& me = jget(p, "metronome");
    if (me.is_object()) {
        metro_.on = jbool(me, "on", metro_.on);
        if (me.contains("volume")) metro_.volume = (float)dbToGain(clamp(jnum(me, "volume", -10), -150.0, 12.0));
        const json& a = jget(me, "accents");
        if (a.is_array()) {
            metro_.accents.clear();
            for (auto& v : a) if (v.is_number() && metro_.accents.size() < 128) metro_.accents.push_back((float)clamp(v.get<double>(), 0.0, 1.0));
        }
    }
    double a4 = clamp(jnum(p, "a4", a4_), 300.0, 600.0);
    if (a4 != a4_) { a4_ = a4; tune_ = 12 * std::log2(a4 / 440); for (auto& k : tracks_) k->seq.reset(); }
    touch();
    return json::object();
}

TrackDef& Engine::track(const json& p, const char* key) {
    std::string id = jstr(p, key);
    for (auto& t : tracks_) if (t->id == id) return *t;
    throw ApiError{"no_track", id.empty() ? "No track was named." : "There is no track " + id + "."};
}

void Engine::parseTrack(TrackDef& t, const json& j) {
    t.name = jstr(j, "name", t.id);
    t.kind = t.id == "master" ? "master" : jstr(j, "kind", "track");
    if (t.kind == "master" && t.id != "master") t.kind = "bus";
    t.vol = jnum(j, "vol", 0);
    t.pan = jnum(j, "pan", 0);
    t.width = jnum(j, "width", 1);
    t.mute = jbool(j, "mute", false);
    t.solo = jbool(j, "solo", false);
    t.arm = jbool(j, "arm", false);
    t.monitor = jbool(j, "monitor", false);
    t.inputKind = jstr(jget(j, "input"), "kind", "midi");
    t.inputChannel = std::max(0, jint(jget(j, "input"), "channel", 0));
    t.output = jstr(j, "output", "master");
    if (t.output.empty()) t.output = "master";
    t.sends.clear();
    for (auto& s : jget(j, "sends")) {
        SendDef d{jstr(s, "to"), jnum(s, "level", 0), jbool(s, "pre", false), jbool(s, "sidechain", false)};
        if (!d.to.empty()) t.sends.push_back(d);
    }
    const std::vector<ClipDef> old = std::move(t.clips);       // keeps stretched copies that are still wanted
    t.clips.clear();
    for (auto& c : jget(j, "clips")) {
        if (!c.is_object()) continue;
        ClipDef d;
        d.audio = jstr(c, "kind", "midi") == "audio";
        d.mute = jbool(c, "mute", false);
        d.loop = jbool(c, "loop", false);
        d.reverse = jbool(c, "reverse", false);
        d.pos = jnum(c, "pos", 0);
        d.len = jnum(c, "len", 0);
        d.offset = std::max(0.0, jnum(c, "offset", 0));
        d.loopLen = jnum(c, "loopLen", 0);
        d.transpose = clamp(jnum(c, "transpose", 0), -120.0, 120.0);
        d.rate = clamp(jnum(c, "rate", 1), 0.01, 16.0);
        d.gain = clamp(jnum(c, "gain", 0), -150.0, 48.0);
        d.fadeIn = std::max(0.0, jnum(c, "fadeIn", 0));
        d.fadeOut = std::max(0.0, jnum(c, "fadeOut", 0));
        d.file = jstr(c, "file");
        d.id = jstr(c, "id");
        d.stretch = clamp(jnum(c, "stretch", 1), 0.25, 4.0);
        d.pitch = clamp(jnum(c, "pitch", 0), -2400.0, 2400.0);
        const double factor = d.stretch * d.pitchRatio();
        if (d.audio && !d.file.empty() && std::fabs(factor - 1) > 1e-7) {
            d.twin = stretcher_->get(d.file, factor);
            d.told = d.twin->state != Stretcher::Working;
        }
        const json& notes = jget(c, "notes");
        if (notes.is_array()) d.notes.reserve(notes.size());
        for (auto& n : notes) {
            if (!n.is_object()) continue;
            d.notes.push_back({jnum(n, "p", 0), std::max(0.0, jnum(n, "len", 0)), (float)(jnum(n, "key", 60) + jnum(n, "cents", 0) / 100), unit(jnum(n, "vel", 0.8))});
        }
        for (auto& n : jget(c, "ccs")) {
            if (!n.is_object()) continue;
            int cc = clamp(jint(n, "cc", 0), 0, 129);
            double v = jnum(n, "value", 0);
            d.ccs.push_back({jnum(n, "p", 0), cc, cc == 129 ? (float)clamp(v, -60.0, 60.0) : unit(v)});
        }
        t.clips.push_back(std::move(d));
    }
    t.lanes.clear();
    for (auto& a : jget(j, "automation")) {
        LaneDef l;
        l.target = jstr(a, "target");
        for (auto& pt : jget(a, "points")) {
            LaneDef::Pt q{0, 0, 1};
            std::string shape = "linear";
            if (pt.is_array() && pt.size() >= 2 && pt[0].is_number() && pt[1].is_number()) {
                q.beat = pt[0].get<double>();
                q.value = pt[1].get<double>();
                if (pt.size() > 2 && pt[2].is_string()) shape = pt[2].get<std::string>();
            } else if (pt.is_object()) {
                q.beat = jnum(pt, "beat", 0); q.value = jnum(pt, "value", 0); shape = jstr(pt, "shape", "linear");
            } else {
                continue;
            }
            if (!std::isfinite(q.beat) || !std::isfinite(q.value)) continue;
            q.shape = shape == "hold" ? 0 : shape == "smooth" ? 2 : 1;
            l.pts.push_back(q);
        }
        if (!l.target.empty() && !l.pts.empty()) t.lanes.push_back(std::move(l));
    }
    t.seq.reset();
    t.clanes.reset();
}
void Engine::applyLevels(TrackDef& t) {
    t.rt->vol = (float)dbToGain(clamp(t.vol, -150.0, 24.0));
    t.rt->pan = (float)clamp(t.pan, -1.0, 1.0);
    t.rt->width = (float)clamp(t.width, 0.0, 2.0);
    t.rt->mute = t.mute;
    bool audio = t.inputKind == "audio";
    t.rt->inputChannel = audio ? t.inputChannel : -1;
    t.rt->monitor = audio && t.monitor;
    t.rt->recordMidi = t.arm && !audio;
}

json Engine::trackPut(const json& q) {
    const json& p = jget(q, "track").is_object() ? jget(q, "track") : q;
    std::string id = jstr(p, "id");
    if (id.empty()) throw ApiError{"bad_params", "A track needs an id."};
    TrackDef* t = nullptr;
    for (auto& k : tracks_) if (k->id == id) t = k.get();
    if (!t) {
        auto n = std::make_unique<TrackDef>();
        n->id = id;
        n->rt = std::make_shared<TrackRt>();
        n->rt->id = id;
        n->rt->uid = nextUid_++;
        t = n.get();
        tracks_.insert(tracks_.end() - (tracks_.empty() ? 0 : 1), std::move(n));  // the master stays last
    }
    auto routing = [&] { std::string k = t->output; for (auto& s : t->sends) k += "\n" + s.to; return k; };
    std::string before = routing();
    parseTrack(*t, p);
    if (!t->routed || routing() != before) t->routed = ++routeGen_;
    applyLevels(*t);
    // Compiled right away, so warnings come with the reply.
    t->warnings.clear();
    t->seq = compileSeq(*t, rate_);
    std::vector<std::string> w = t->warnings;
    routes(&w, id);
    updateAudible();
    touch();
    json r = {{"warnings", w}}, busy = json::array();
    for (auto& c : t->clips) if (!c.told) busy.push_back(c.id);
    if (!busy.empty()) r["preparing"] = busy;
    return r;
}
json Engine::trackRemove(const json& p) {
    TrackDef& t = track(p, "id");
    if (t.id == "master") throw ApiError{"bad_params", "The master track cannot be removed."};
    for (auto& f : t.fx) { if (f->editorOpen) f->rt->plug->closeEditor(); fx_.erase(f->id); }
    { std::lock_guard<std::mutex> g(liveMutex_); liveTracks_.erase(t.id); }
    std::string id = t.id;
    tracks_.erase(std::find_if(tracks_.begin(), tracks_.end(), [&](auto& k) { return k->id == id; }));
    updateAudible();
    touch();
    return json::object();
}
json Engine::trackOrder(const json& p) {
    std::unordered_map<std::string, int> pos;
    int n = 0;
    for (auto& s : jget(p, "ids")) if (s.is_string()) pos[s.get<std::string>()] = n++;
    std::stable_sort(tracks_.begin(), tracks_.end(), [&](auto& a, auto& b) {
        auto key = [&](const TrackDef& t) { if (t.id == "master") return INT32_MAX; auto it = pos.find(t.id); return it == pos.end() ? INT32_MAX - 1 : it->second; };
        return key(*a) < key(*b);
    });
    touch();
    return json::object();
}
json Engine::trackLevel(const json& p) {
    TrackDef& t = track(p, "id");
    t.vol = jnum(p, "vol", t.vol);
    t.pan = jnum(p, "pan", t.pan);
    t.width = jnum(p, "width", t.width);
    t.mute = jbool(p, "mute", t.mute);
    t.solo = jbool(p, "solo", t.solo);
    bool arm = jbool(p, "arm", t.arm);
    if (arm != t.arm) touch();  // an armed empty track leaves latency compensation
    t.arm = arm;
    t.monitor = jbool(p, "monitor", t.monitor);
    applyLevels(t);
    updateAudible();
    return json::object();
}

// ---- compiling ---------------------------------------------------------------

std::shared_ptr<AudioSource> Engine::source(const std::string& file, std::string& err) {
    std::string key = file + "|" + std::to_string(fileSizeUtf8(file));
    if (auto s = sources_[key].lock()) return s;
    auto s = AudioSource::open(file, err);
    if (s) sources_[key] = s;
    else sources_.erase(key);
    return s;
}

std::shared_ptr<const TrackSeq> Engine::compileSeq(TrackDef& t, double rate) {
    auto q = std::make_shared<TrackSeq>();
    q->gen = ++seqGen_;
    const double tune = tune_.load();
    std::map<int, std::vector<std::pair<double, float>>> ccs;
    auto frame = [&](double b) { return tempo_.beatToFrame(b, rate); };
    // Notes come sorted, so the tempo search nearly always hits the same entry.
    for (auto& c : t.clips) {
        if (c.mute || c.len <= 0) continue;
        double end = c.pos + c.len;
        if (c.audio) {
            std::string err;
            std::shared_ptr<AudioSource> s;
            double longer = 1;
            if (c.twin) {
                int st = c.twin->state;
                if (st == Stretcher::Working) continue;          // silent until checkStretched() hears of it
                err = c.twin->err;
                if (st == Stretcher::Ready) s = source(c.twin->file, err);
                // The copy is deleted with its last user, and only after the file is closed.
                if (s) s = std::shared_ptr<AudioSource>(s.get(), [s, twin = c.twin](AudioSource*) mutable { s.reset(); twin.reset(); });
                longer = c.twin->factor;
            } else if (!c.file.empty()) {
                s = source(c.file, err);
            }
            if (!s) { t.warnings.push_back(err.empty() ? "An audio clip names no file." : err); continue; }
            AudioClipRt a{};
            a.start = frame(c.pos);
            a.end = frame(end);
            a.src = s;
            a.offset = c.offset * s->rate * longer;
            if (std::fabs(a.offset - std::round(a.offset)) < 1e-3) a.offset = std::round(a.offset);  // 0.1 s times 48000 is not quite whole
            a.ratio = clamp(c.rate * c.pitchRatio() * s->rate / rate, 0.001, 64.0);
            a.gain = (float)dbToGain(c.gain);
            a.fadeIn = frame(c.pos + std::min(c.fadeIn, c.len)) - a.start;
            a.fadeOut = a.end - frame(end - std::min(c.fadeOut, c.len));
            a.reverse = c.reverse;
            a.loop = c.loop;
            if (a.end > a.start) q->clips.push_back(std::move(a));
            continue;
        }
        double period = c.loopLen;
        if (c.loop && period <= 0) {
            for (auto& n : c.notes) period = std::max(period, n.p + n.len);
            period = std::ceil(period - 1e-9);
        }
        bool loop = c.loop && period > 1e-3;
        double k0 = loop ? std::floor(c.offset / period) : 0, k1 = loop ? std::ceil((c.offset + c.len) / period) : 1;
        if ((k1 - k0) * (double)c.notes.size() > 3e6) { t.warnings.push_back("A looped clip holds too many notes; its end is left out."); k1 = k0 + std::floor(3e6 / (double)c.notes.size()); }
        float gain = (float)std::pow(10.0, c.gain / 40);
        for (double k = k0; k < k1; ++k) {
            double shift = c.pos - c.offset + k * period;
            for (auto& n : c.notes) {
                if (loop && n.p >= period) continue;
                double a = n.p + shift, b = a + n.len;
                if (loop) b = std::min(b, shift + period);
                if (a >= end || (b <= c.pos && a < c.pos)) continue;
                a = std::max(a, c.pos);
                b = std::min(b, end);
                SeqNote s;
                s.beat = a;
                s.start = frame(a);
                s.end = std::max(frame(b), s.start + 48);
                double key = n.key + c.transpose + tune, whole = clamp(std::floor(key + 0.5), 0.0, 127.0);
                s.key = (int16_t)whole;
                s.cents = (float)((key - whole) * 100);
                if (std::fabs(s.cents - std::round(s.cents * 100) / 100) < 1e-3) s.cents = std::round(s.cents * 100) / 100;
                s.vel = clamp(n.vel * gain, 0.0f, 1.0f);
                q->notes.push_back(s);
            }
            for (auto& e : c.ccs) {
                double a = e.p + shift;
                if ((loop && e.p >= period) || a >= end || a < c.pos - 1e-9) continue;
                ccs[e.cc].push_back({std::max(a, c.pos), e.value});
            }
        }
        // A bend must not outlive the clip that made it.
        auto w = ccs.find(129);
        if (w != ccs.end() && !w->second.empty() && w->second.back().second != 0) w->second.push_back({end, 0.0f});
    }
    std::sort(q->notes.begin(), q->notes.end(), [](const SeqNote& a, const SeqNote& b) { return a.start != b.start ? a.start < b.start : a.key < b.key; });
    int64_t m = INT64_MIN;
    for (auto& n : q->notes) q->noteEnd.push_back(m = std::max(m, n.end));
    for (auto& kv : ccs) {
        std::stable_sort(kv.second.begin(), kv.second.end(), [](auto& a, auto& b) { return a.first < b.first; });
        SeqCcLane l;
        l.cc = (int16_t)kv.first;
        for (auto& e : kv.second) { l.frame.push_back(frame(e.first)); l.value.push_back(e.second); }
        q->ccs.push_back(std::move(l));
    }
    std::stable_sort(q->clips.begin(), q->clips.end(), [](const AudioClipRt& a, const AudioClipRt& b) { return a.start < b.start; });
    m = INT64_MIN;
    for (auto& c : q->clips) q->clipEnd.push_back(m = std::max(m, c.end));
    return q;
}

std::shared_ptr<const std::vector<Lane>> Engine::compileLanes(TrackDef& t, double rate) {
    auto v = std::make_shared<std::vector<Lane>>();
    for (auto& d : t.lanes) {
        Lane l;
        bool gain = false;
        if (d.target == "vol") { l.kind = LaneKind::Vol; gain = true; }
        else if (d.target == "pan") l.kind = LaneKind::Pan;
        else if (d.target == "mute") l.kind = LaneKind::Mute;
        else if (d.target.compare(0, 5, "send:") == 0) { l.kind = LaneKind::Send; l.target = d.target.substr(5); gain = true; }
        else if (d.target.compare(0, 3, "fx:") == 0) {
            size_t c = d.target.find(':', 3);
            if (c == std::string::npos) continue;
            l.kind = LaneKind::Fx;
            l.target = d.target.substr(3, c - 3);
            auto f = fx_.find(l.target);
            if (f == fx_.end()) continue;  // may still be added; fx.add compiles the lanes again
            std::string pid = d.target.substr(c + 1);
            auto i = f->second->byId.find(pid);
            if (i == f->second->byId.end()) continue;
            l.param = i->second;
        } else continue;
        for (auto& p : d.pts) {
            double x = p.value;
            if (gain) x = std::cbrt(dbToGain(clamp(x, -150.0, 24.0)));
            else if (l.kind == LaneKind::Pan) x = clamp(x, -1.0, 1.0);
            else x = clamp(x, 0.0, 1.0);
            l.pts.push_back({tempo_.beatToFrame(p.beat, rate), (float)x, l.kind == LaneKind::Mute ? (uint8_t)0 : p.shape});
        }
        std::stable_sort(l.pts.begin(), l.pts.end(), [](auto& a, auto& b) { return a.frame < b.frame; });
        v->push_back(std::move(l));
    }
    return v;
}

// All connections that keep the graph free of circles, outputs first.
// Indices are positions in tracks_.
std::vector<Engine::Edge> Engine::routes(std::vector<std::string>* warn, const std::string& only) {
    std::unordered_map<std::string, int> at;
    for (size_t i = 0; i < tracks_.size(); ++i) at[tracks_[i]->id] = (int)i;
    int n = (int)tracks_.size(), master = n - 1;
    std::vector<std::vector<int>> next((size_t)n);
    std::vector<Edge> out;
    auto reaches = [&](int a, int b) {
        std::vector<int> st{a};
        std::vector<bool> seen((size_t)n);
        while (!st.empty()) {
            int x = st.back(); st.pop_back();
            if (x == b) return true;
            if (seen[(size_t)x]) continue;
            seen[(size_t)x] = true;
            for (int y : next[(size_t)x]) st.push_back(y);
        }
        return false;
    };
    auto say = [&](const TrackDef& t, const std::string& s) { if (warn && (only.empty() || t.id == only)) warn->push_back(s); };
    auto add = [&](int a, int b, const SendDef* s) {
        if (a == b || reaches(b, a)) return false;
        next[(size_t)a].push_back(b);
        out.push_back({a, b, s});
        return true;
    };
    std::vector<int> order((size_t)n);
    for (int i = 0; i < n; ++i) order[(size_t)i] = i;
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return tracks_[(size_t)a]->routed < tracks_[(size_t)b]->routed; });
    for (int i : order) {
        const TrackDef& t = *tracks_[(size_t)i];
        if (i == master) continue;
        auto it = at.find(t.output);
        int to = it == at.end() ? master : it->second;
        if (it == at.end()) say(t, t.name + " plays to a bus that does not exist; it goes to the master instead.");
        if (!add(i, to, nullptr)) { say(t, "The output of " + t.name + " would run in a circle; it goes to the master instead."); add(i, master, nullptr); }
    }
    for (int i : order) {
        const TrackDef& t = *tracks_[(size_t)i];
        for (auto& s : t.sends) {
            auto it = at.find(s.to);
            if (it == at.end()) { say(t, "A send of " + t.name + " goes to a track that does not exist and is left out."); continue; }
            if (i == master || !add(i, it->second, &s)) say(t, "A send of " + t.name + " to " + tracks_[(size_t)it->second]->name + " would run in a circle and is left out.");
        }
    }
    return out;
}

void Engine::updateAudible() {
    size_t n = tracks_.size();
    std::vector<bool> on(n, false);
    bool any = false;
    for (size_t i = 0; i + 1 < n; ++i) if (tracks_[i]->solo) { on[i] = true; any = true; }
    if (any) {
        auto r = routes(nullptr, "");
        auto down = on, up = on;
        for (bool more = true; more;) {
            more = false;
            for (auto& e : r) {
                if (down[(size_t)e.from] && !down[(size_t)e.to]) { down[(size_t)e.to] = true; more = true; }
                if (up[(size_t)e.to] && !up[(size_t)e.from]) { up[(size_t)e.from] = true; more = true; }
            }
        }
        for (size_t i = 0; i < n; ++i) on[i] = down[i] || up[i];
    }
    for (size_t i = 0; i < n; ++i) tracks_[i]->rt->audible = !any || on[i] || i + 1 == n;
}

std::shared_ptr<Snapshot> Engine::compile(double rate, bool render) {
    auto s = std::make_shared<Snapshot>();
    s->sampleRate = rate;
    s->tempo = tempo_;
    s->tempoGen = tempoGen_;
    s->loopStart = tempo_.beatToFrame(loopStart_, rate);
    s->loopEnd = tempo_.beatToFrame(loopEnd_, rate);
    s->loopOn = !render && loopOn_ && s->loopEnd - s->loopStart > rate / 50;  // shorter loops only buzz
    s->loopStartBeat = loopStart_;
    s->loopEndBeat = loopEnd_;
    if (!render) s->metronome = metro_;
    size_t n = tracks_.size();
    auto r = routes(nullptr, "");
    std::vector<int> level(n, 0);
    for (bool more = true; more;) {
        more = false;
        for (auto& e : r) if (level[(size_t)e.to] < level[(size_t)e.from] + 1) { level[(size_t)e.to] = level[(size_t)e.from] + 1; more = true; }
    }
    int top = 0;
    for (int l : level) top = std::max(top, l);
    level[n - 1] = std::max(top, level[n - 1]);
    if (n > 1) for (size_t i = 0; i + 1 < n; ++i) if (level[i] >= level[n - 1]) level[n - 1] = level[i] + 1;
    std::vector<int> order(n), where(n);
    for (size_t i = 0; i < n; ++i) order[i] = (int)i;
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return level[(size_t)a] < level[(size_t)b]; });
    for (size_t i = 0; i < n; ++i) where[(size_t)order[i]] = (int)i;
    std::unordered_map<std::string, std::shared_ptr<SendRt>> used;
    std::vector<int> latOut(n, 0);
    const int maxLat = (int)rate * 4;
    for (size_t k = 0; k < n; ++k) {
        size_t ti = (size_t)order[k];
        TrackDef& t = *tracks_[ti];
        if (k == 0 || level[ti] != level[(size_t)order[k - 1]]) s->levelStart.push_back((int)k);
        SnapNode nd;
        if (render) {
            nd.rt = std::make_shared<TrackRt>();
            nd.rt->id = t.id;
            nd.rt->uid = t.rt->uid;
            std::swap(nd.rt, t.rt);
            applyLevels(t);
            t.rt->audible = nd.rt->audible.load();
            std::swap(nd.rt, t.rt);
            nd.rt->monitor = false;
            nd.seq = compileSeq(t, rate);
            nd.lanes = compileLanes(t, rate);
        } else {
            nd.rt = t.rt;
            if (!t.seq) t.seq = compileSeq(t, rate);
            if (!t.clanes) t.clanes = compileLanes(t, rate);
            nd.seq = t.seq;
            nd.lanes = t.clanes;
        }
        for (size_t i = 0; i < nd.lanes->size(); ++i) {
            LaneKind kd = (*nd.lanes)[i].kind;
            if (kd == LaneKind::Vol) nd.laneVol = (int)i;
            if (kd == LaneKind::Pan) nd.lanePan = (int)i;
            if (kd == LaneKind::Mute) nd.laneMute = (int)i;
        }
        for (auto& e : r) if ((size_t)e.to == ti) nd.latencyIn = std::max(nd.latencyIn, latOut[(size_t)e.from]);
        std::unordered_map<std::string, int> dup;
        for (auto& e : r) {
            if ((size_t)e.to != ti) continue;
            TrackDef& f = *tracks_[(size_t)e.from];
            SnapEdge x{};
            x.src = where[(size_t)e.from];
            x.pre = e.send && e.send->pre;
            x.sidechain = e.send && e.send->sidechain;
            nd.sidechain |= x.sidechain;
            x.lane = -1;
            x.delay = std::min(nd.latencyIn - latOut[(size_t)e.from], maxLat);
            // What is played by hand is not held back for look-ahead effects elsewhere.
            if (!render && f.arm && f.seq && f.seq->notes.empty() && f.seq->clips.empty()) x.delay = 0;
            if (e.send) {
                auto& fl = *s->nodes[(size_t)x.src].lanes;
                for (size_t i = 0; i < fl.size(); ++i) if (fl[i].kind == LaneKind::Send && fl[i].target == e.send->to) x.lane = (int)i;
            }
            std::string key = f.id + "\n" + t.id + (e.send ? x.sidechain ? "\nc" : "\ns" : "\no");
            key += std::to_string(dup[key]++);
            std::shared_ptr<SendRt> rt = render ? nullptr : edges_[key];
            if (!rt || rt->delay.maxDelay() < x.delay) {
                rt = std::make_shared<SendRt>();
                rt->delay.prepare(std::max(2048 - kMaxBlock - 4, x.delay * 2), kMaxBlock);
            }
            rt->level = e.send ? (float)dbToGain(clamp(e.send->level, -150.0, 24.0)) : 1.0f;
            used[key] = rt;
            x.rt = rt;
            nd.in.push_back(std::move(x));
        }
        int lat = nd.latencyIn;
        for (auto& f : t.fx) {
            SnapFx x;
            int l = clamp(f->latency, 0, maxLat);
            if (render) {
                x.rt = std::make_shared<FxRt>();
                x.rt->id = f->id; x.rt->plug = f->rt->plug; x.rt->bypass = f->rt->bypass.load(); x.rt->dead = f->rt->dead.load();
                x.rt->instrument = f->rt->instrument; x.rt->bendAsCc = f->rt->bendAsCc.load();
                if (l) { x.dry = std::make_shared<DelayLine>(); x.dry->prepare(l, kMaxBlock); }
            } else {
                x.rt = f->rt;
                if (l && (!f->dry || f->dry->maxDelay() < l)) { f->dry = std::make_shared<DelayLine>(); f->dry->prepare(l * 2, kMaxBlock); }
                x.dry = f->dry;
            }
            x.latency = l;
            x.latencyBefore = lat - nd.latencyIn;
            lat += l;
            for (size_t i = 0; i < nd.lanes->size(); ++i) if ((*nd.lanes)[i].kind == LaneKind::Fx && (*nd.lanes)[i].target == f->id) x.lanes.push_back((int)i);
            nd.fx.push_back(std::move(x));
        }
        nd.latencyOut = latOut[ti] = lat;
        s->nodes.push_back(std::move(nd));
    }
    s->levelStart.push_back((int)n);
    s->latency = s->nodes.back().latencyOut;
    if (!render) edges_ = std::move(used);
    return s;
}

void Engine::flush() {
    if (!dirty_) return;
    dirty_ = false;
    auto s = compile(rate_, false);
    Streamer::Plan pl;
    for (auto& n : s->nodes) if (!n.seq->clips.empty()) pl.seqs.push_back(n.seq);
    pl.rate = rate_;
    pl.loop = s->loopOn;
    pl.loopStart = s->loopStart;
    pl.loopEnd = s->loopEnd;
    bool audio = !pl.seqs.empty();
    stream_->setPlan(std::move(pl));
    PlayState st = proc_->state();
    if (audio && st != PlayState::Stopped && st != PlayState::Paused) stream_->prime(proc_->position(), 0.4);
    updateAudible();
    proc_->publish(s);
    std::lock_guard<std::mutex> g(liveMutex_);
    liveTracks_.clear();
    for (auto& t : tracks_) liveTracks_[t->id] = t->rt->uid;
}

double Engine::beatOf(int64_t f) const { return tempo_.frameToBeat(f, rate_); }
int64_t Engine::frameOf(double b) const { return tempo_.beatToFrame(b, rate_); }

// ---- transport ---------------------------------------------------------------

void Engine::sendCommand(Command c) {
    c.arrivalNs = nowNs();
    if (!proc_->send(c)) throw ApiError{"busy", "The engine is too busy to take this command."};
}
void Engine::requireIdle() const {
    if (render_) throw ApiError{"rendering", "A render is running."};
}
void Engine::startTransport(const json& p, bool rec) {
    requireIdle();
    if (!running()) throw ApiError{"no_device", "No audio device is open."};
    if (rec_->active()) stop({});
    flush();
    double from = jnum(p, "from", proc_->state() == PlayState::Stopped || proc_->state() == PlayState::Paused ? stopBeat_ : beatOf(proc_->heardPosition()));
    Command c;
    c.type = Command::Play;
    c.pos = c.countInFrom = frameOf(from);
    c.record = rec;
    if (jget(p, "to").is_number()) c.stopAt = std::max(c.pos + 1, frameOf(jnum(p, "to", 0)));
    if (rec) {
        double bars = clamp(jnum(p, "countInBars", 0), 0.0, 16.0);
        if (bars > 0) {
            auto b = tempo_.barAt(from);
            c.countInFrom = frameOf(from - bars * b.length);
        }
        const json& pu = jget(p, "punch");
        if (pu.is_object()) {
            if (jget(pu, "start").is_number()) c.punchIn = frameOf(jnum(pu, "start", 0));
            if (jget(pu, "end").is_number()) c.punchOut = frameOf(jnum(pu, "end", 0));
        }
    }
    stream_->prime(c.pos, 0.75);
    if (loopOn_) stream_->prime(frameOf(loopStart_), 0.5);
    stopBeat_ = from;
    Command r;
    r.type = Command::ResetLoudness;
    sendCommand(r);
    sendCommand(c);
}
json Engine::play(const json& p) { startTransport(p, false); return {{"beat", stopBeat_}}; }
json Engine::record(const json& p) {
    requireIdle();
    if (!running()) throw ApiError{"no_device", "No audio device is open."};
    Recorder::Setup s;
    s.rate = rate_;
    s.dir = jstr(p, "dir", tempDirUtf8() + "maqamusic-takes");
    s.inputChannels = virtual_ ? virtualInputs_ : dev_->info().inputChannels;
    s.roundTrip = proc_->outputLatency() + proc_->inputLatency();
    bool any = false;
    for (auto& t : tracks_) {
        if (!t->arm) continue;
        any = true;
        if (t->inputKind == "audio") s.audio.push_back({t->id, t->name, t->inputChannel});
    }
    if (!any) throw ApiError{"nothing_armed", "No track is armed for recording."};
    if (rec_->active()) stop({});
    readRecorded();
    flush();
    s.roundTrip += proc_->snapshot()->latency;
    std::string err;
    if (!rec_->begin(s, err)) throw ApiError{"record_failed", err};
    startTransport(p, true);
    return {{"beat", stopBeat_}};
}
json Engine::stop(const json&) {
    Command c;
    c.type = Command::Stop;
    c.pos = frameOf(stopBeat_);
    sendCommand(c);
    return {{"beat", stopBeat_}};
}
json Engine::pause(const json&) {
    if (proc_->state() != PlayState::Stopped && proc_->state() != PlayState::Paused) stopBeat_ = beatOf(proc_->heardPosition());
    Command c;
    c.type = Command::Pause;
    c.pos = frameOf(stopBeat_);
    sendCommand(c);
    return {{"beat", stopBeat_}};
}
json Engine::locate(const json& p) {
    if (rec_->active()) throw ApiError{"recording", "The position cannot change while recording."};
    double b = jnum(p, "beat", 0);
    flush();
    stream_->prime(frameOf(b), 0.5);
    stopBeat_ = b;
    Command c;
    c.type = Command::Locate;
    c.pos = frameOf(b);
    sendCommand(c);
    return {{"beat", b}};
}
static const char* stateName(PlayState s) {
    static const char* n[] = {"stopped", "playing", "recording", "countin", "paused"};
    return n[(int)s];
}
json Engine::status(const json&) {
    PlayState s = proc_->state();
    bool still = s == PlayState::Stopped || s == PlayState::Paused;
    double b = still ? stopBeat_ : beatOf(proc_->heardPosition());
    auto bar = tempo_.barAt(b);
    return {{"state", stateName(s)}, {"beat", b}, {"seconds", tempo_.beatToSeconds(b)}, {"bar", bar.bar + 1}, {"beatInBar", 1 + bar.beatInBar * bar.den / 4},
            {"num", bar.num}, {"den", bar.den}, {"bpm", tempo_.bpmAt(b)}};
}
void Engine::emitState() {
    PlayState s = proc_->state();
    if ((int)s == shownState_) return;
    shownState_ = (int)s;
    bool still = s == PlayState::Stopped || s == PlayState::Paused;
    emit_({{"ev", "transport.state"}, {"state", stateName(s)}, {"beat", still ? stopBeat_ : beatOf(proc_->position())}});
}

// ---- live --------------------------------------------------------------------

static bool liveCommand(const std::string& m, const json& p, double tune, Command& c) {
    c.arrivalNs = nowNs();
    if (m == "live.note") {
        c.type = jbool(p, "on", true) ? Command::NoteOn : Command::NoteOff;
        c.voice = jint(p, "voice", 0) & 0x3FFFFFFF;
        double key = jnum(p, "key", 60) + jnum(p, "cents", 0) / 100 + tune, whole = clamp(std::floor(key + 0.5), 0.0, 127.0);
        c.key = (int16_t)whole;
        c.cents = (float)((key - whole) * 100);
        c.value = unit(jnum(p, "vel", 0.8));
        if (c.type == Command::NoteOn && c.value <= 0) c.type = Command::NoteOff;
    } else if (m == "live.bend") {
        c.type = Command::Bend;
        c.cents = (float)(clamp(jnum(p, "semitones", 0), -120.0, 120.0) * 100);
    } else if (m == "live.cc") {
        c.type = Command::Cc;
        c.cc = (int16_t)clamp(jint(p, "cc", 0), 0, 128);
        c.value = unit(jnum(p, "value", 0));
    } else if (m == "live.panic") {
        c.type = Command::Panic;
    } else {
        return false;
    }
    return true;
}
bool Engine::fastLive(const std::string& m, const json& p) {
    if (m.compare(0, 5, "live.") != 0) return false;
    if (m == "live.board") {
        // Its own queue, its own order: nothing the project does holds it up.
        if (!LiveBoard::quick(p)) return false;
        try { board_->command(p, nowNs()); } catch (const std::exception& e) { fprintf(stderr, "live: %s\n", e.what()); }
        return true;
    }
    if (rendering_.load()) return true;             // nothing would sound; dropping beats a burst afterwards
    // Order matters more than speed: once one waits in the main queue, the
    // rest follow it, or a note-off could overtake its note-on.
    if (liveQueued_.load() > 0 || m == "live.panic") return false;
    Command c;
    if (!liveCommand(m, p, tune_.load(), c)) return false;
    {
        std::lock_guard<std::mutex> g(liveMutex_);
        auto it = liveTracks_.find(jstr(p, "track"));
        if (it == liveTracks_.end()) return false;
        c.track = it->second;
    }
    return proc_->send(c);
}
json Engine::liveNote(const json& p) {
    Command c;
    if (dirty_) flush();
    liveCommand("live.note", p, tune_.load(), c);
    c.track = track(p).rt->uid;
    proc_->send(c);
    return json::object();
}
json Engine::liveBend(const json& p) {
    Command c;
    if (dirty_) flush();
    liveCommand("live.bend", p, tune_.load(), c);
    c.track = track(p).rt->uid;
    proc_->send(c);
    return json::object();
}
json Engine::liveCc(const json& p) {
    Command c;
    if (dirty_) flush();
    liveCommand("live.cc", p, tune_.load(), c);
    c.track = track(p).rt->uid;
    proc_->send(c);
    return json::object();
}
json Engine::liveBoard(const json& p) {
    if (!LiveBoard::quick(p)) {
        try { return board_->command(p, nowNs()); } catch (const std::runtime_error& e) { throw ApiError{"live_failed", e.what()}; }
    }
    fastLive("live.board", p);
    return json::object();
}
json Engine::livePanic(const json&) {
    if (render_) return json::object();
    Command c;
    c.type = Command::Panic;
    proc_->send(c);
    // Plug-ins that ignore a choke are silenced from outside.
    proc_->suspend(true);
    for (auto& f : fx_) f.second->rt->plug->reset();
    proc_->suspend(false);
    return json::object();
}

// ---- meters ------------------------------------------------------------------

json Engine::meterGet(const json& p) {
    json r = json::object();
    const json& want = jget(p, "tracks");
    for (auto& t : tracks_) {
        if (want.is_array() && std::find(want.begin(), want.end(), json(t->id)) == want.end()) continue;
        TrackRt& m = *t->rt;
        json e = {{"peakL", gainToDb(m.peakL.exchange(0))}, {"peakR", gainToDb(m.peakR.exchange(0))}, {"rmsL", gainToDb(m.rmsL)}, {"rmsR", gainToDb(m.rmsR)}, {"clip", m.clip.exchange(false)}};
        if (t->id == "master") {
            e["lufsM"] = proc_->loudness.momentary();
            e["lufsS"] = proc_->loudness.shortTerm();
            e["lufsI"] = proc_->loudness.integrated();
            e["truePeak"] = proc_->loudness.truePeakDb();
        }
        for (auto& f : t->fx)
            if (auto* b = dynamic_cast<Builtin*>(f->rt->plug.get())) if (b->reducesGain()) e["reduction"][f->id] = f->rt->bypass ? 0.0 : std::max(0.0, b->reductionDb());
        r[t->id] = e;
    }
    return r;
}
json Engine::meterReset(const json&) {
    Command c;
    c.type = Command::ResetLoudness;
    sendCommand(c);
    return json::object();
}

// ---- recording and rendering ---------------------------------------------------

void Engine::readRecorded() {
    if (!rec_->active()) return;
    auto idOf = [&](uint32_t uid) -> std::string { for (auto& t : tracks_) if (t->rt->uid == uid) return t->id; return ""; };
    rec_->poll(tempo_, [&](const MidiTake& m) {
        std::string id = idOf(m.track);
        if (id.empty()) return;
        json notes = json::array(), ccs = json::array();
        for (auto& n : m.notes) {
            // The concert pitch was added on the way in; the clip gets it again when it plays.
            double k = n.key + n.cents / 100.0 - tune_.load(), whole = clamp(std::floor(k + 0.5), 0.0, 127.0);
            notes.push_back({{"p", n.p}, {"len", n.len}, {"key", (int)whole}, {"cents", std::round((k - whole) * 1e4) / 100}, {"vel", n.vel}});
        }
        for (auto& c : m.ccs) ccs.push_back({{"p", c.p}, {"cc", c.cc}, {"value", c.value}});
        emit_({{"ev", "record.midi"}, {"track", id}, {"start", m.start}, {"len", m.len}, {"pass", m.pass}, {"notes", notes}, {"ccs", ccs}});
    }, [&](const AudioTake& a) {
        emit_({{"ev", "record.audio"}, {"track", a.track}, {"file", a.file}, {"start", a.start}, {"offset", a.offset}, {"beats", a.beats}, {"pass", a.pass}});
    }, !running());
}

json Engine::renderStart(const json& p) {
    requireIdle();
    RenderJob::Setup s;
    std::string file = jstr(p, "file");
    if (file.empty()) throw ApiError{"bad_params", "The render needs a file name."};
    std::string fmt = jstr(p, "format", "wav24");
    if (!parseFormat(fmt, s.format)) throw ApiError{"bad_params", "The engine cannot write the format " + fmt + "."};
    double from = jnum(p, "from", 0), to = jnum(p, "to", 0);
    if (to <= from) throw ApiError{"bad_params", "The render has no length."};
    int rate = clamp(jint(p, "rate", (int)rate_), 8000, 384000);
    if (rec_->active()) throw ApiError{"recording", "A recording is running."};
    if (proc_->state() != PlayState::Stopped) stop({});
    // A render must not leave out a clip that is still being stretched.
    for (auto& t : tracks_)
        for (auto& c : t->clips) {
            if (!c.twin || c.mute) continue;
            stretcher_->wait(*c.twin);
            if (c.twin->state == Stretcher::Failed) throw ApiError{"bad_file", "A clip of " + t->name + " could not be stretched: " + c.twin->err};
        }
    checkStretched();
    flush();
    s.job = nextJob_++;
    s.oldRate = rate_;
    s.prefader = jbool(p, "prefader", false);
    const json& tl = jget(p, "tail");
    s.tail = tl.is_number() ? clamp(tl.get<double>(), 0.0, 600.0) : -1;
    s.dither = jbool(p, "dither", true);
    s.ceiling = clamp(jnum(p, "ceiling", -1), -24.0, 0.0);
    const json& nm = jget(p, "normalise");
    if (nm.is_string() && nm.get<std::string>() == "peak") s.norm = RenderJob::Setup::Peak;
    else if (nm.is_number()) { s.norm = RenderJob::Setup::Lufs; s.target = clamp(nm.get<double>(), -60.0, 0.0); }
    s.workers = clamp((int)std::thread::hardware_concurrency() - 1, 0, 3);

    proc_->suspend(true);
    rendering_ = true;
    struct Undo { Engine* e; bool armed = true; ~Undo() { if (armed) { e->rendering_ = false; e->proc_->suspend(false); } } } undo{this};
    std::string err;
    bool offline = jbool(p, "offline", true);
    if (rate != (int)rate_) prepareAll(rate, err);
    for (auto& f : fx_) {
        f.second->rt->plug->setOffline(offline);
        f.second->rt->plug->reset();
        s.plugins.push_back(f.second->rt->plug);
    }
    s.snap = compile(rate, true);
    s.from = tempo_.beatToFrame(from, rate);
    s.to = tempo_.beatToFrame(to, rate);
    if (jbool(p, "mix", true)) s.outs.push_back({"", file, -1});
    size_t dot = file.find_last_of('.'), slash = file.find_last_of("/\\");
    std::string stem = dot != std::string::npos && (slash == std::string::npos || dot > slash) ? file.substr(0, dot) : file;
    std::map<std::string, int> names;
    for (auto& id : jget(p, "stems")) {
        if (!id.is_string()) continue;
        for (size_t i = 0; i < s.snap->nodes.size(); ++i) {
            if (s.snap->nodes[i].rt->id != id.get<std::string>()) continue;
            std::string nmx;
            for (auto& t : tracks_) if (t->id == s.snap->nodes[i].rt->id) for (char c : t->name) nmx += (unsigned char)c < 32 || strchr("<>:\"/\\|?*", c) ? '_' : c;
            int k = names[nmx]++;
            if (k) nmx += " " + std::to_string(k + 1);
            s.outs.push_back({s.snap->nodes[i].rt->id, stem + " - " + nmx + formatExtension(s.format), (int)i});
        }
    }
    if (s.outs.empty()) {
        for (auto& f : fx_) f.second->rt->plug->setOffline(false);
        if (rate != (int)rate_) prepareAll(rate_, err);
        throw ApiError{"bad_params", "There is nothing to render: no mix and no known stem."};
    }
    int job = s.job;
    render_ = std::make_unique<RenderJob>(std::move(s));
    undo.armed = false;
    return {{"job", job}};
}
json Engine::renderCancel(const json& p) {
    if (render_ && (!p.contains("job") || jint(p, "job", 0) == render_->setup().job)) render_->cancel();
    return json::object();
}
void Engine::finishRender() {
    if (!render_) return;
    RenderJob& r = *render_;
    int job = r.setup().job;
    if (!r.finished()) {
        double x = r.progress();
        if (x - r.shown >= 0.02) { r.shown = x; emit_({{"ev", "render.progress"}, {"job", job}, {"progress", x}}); }
        if (!r.stalled && nowNs() - r.lastBeat() > 30000000000ll) {
            r.stalled = true;
            r.cancel();
            emit_({{"ev", "render.stalled"}, {"job", job}, {"e", "A plug-in has not answered for 30 seconds. Some plug-ins hang in off-line mode; try again with offline set to false."}});
        }
        return;
    }
    RenderJob::Result res = r.result();
    auto setup = r.setup();
    render_.reset();                    // joins the thread
    std::string err;
    for (auto& p : setup.plugins) { p->setOffline(false); p->reset(); }
    if (setup.snap->sampleRate != rate_) prepareAll(rate_, err);
    setup.snap.reset();
    setup.plugins.clear();
    rendering_ = false;
    proc_->suspend(false);
    if (res.ok) {
        json files = json::array();
        for (auto& o : setup.outs) files.push_back({{"track", o.track.empty() ? json() : json(o.track)}, {"file", o.file}});
        emit_({{"ev", "render.done"}, {"job", job}, {"files", files}, {"lufs", res.lufs}, {"truePeak", res.truePeak}, {"seconds", res.seconds}, {"gain", res.gain}, {"limited", res.limited}, {"took", res.took}});
    } else {
        emit_({{"ev", "render.failed"}, {"job", job}, {"e", res.error}, {"code", res.cancelled ? "cancelled" : "failed"}});
    }
}

// ---- housekeeping ----------------------------------------------------------------

// Clips whose stretched copy has been finished start to sound.
void Engine::checkStretched() {
    if (!stretcher_->finished()) return;
    for (auto& t : tracks_)
        for (auto& c : t->clips) {
            if (c.told || c.twin->state == Stretcher::Working) continue;
            c.told = true;
            t->seq.reset();
            touch();
            if (c.twin->state == Stretcher::Ready) emit_({{"ev", "clip.ready"}, {"track", t->id}, {"clip", c.id}});
            else emit_({{"ev", "clip.failed"}, {"track", t->id}, {"clip", c.id}, {"e", c.twin->err}});
        }
}

void Engine::idle() {
    if (!rendering_) checkStretched();
    board_->idle();
    if (dirty_) flush();
    proc_->collect();
    glue_->idle();
    pollPlugins();
    readRecorded();
    emitState();
    finishRender();
    checkDevice();
}

}  // namespace mq
