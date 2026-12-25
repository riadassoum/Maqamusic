// Plug-ins of a track and questions about files.
#include "analyse.h"
#include "dsp/builtin.h"
#include "engine.h"
#include "hostglue.h"

namespace mq {

std::unique_ptr<IPlugin> (*gTestPlugin)(const PluginDesc&) = nullptr;

std::shared_ptr<FxEntry> Engine::fx(const json& p) {
    std::string id = jstr(p, "fx");
    auto it = fx_.find(id);
    if (it == fx_.end()) throw ApiError{"no_fx", id.empty() ? "No effect was named." : "There is no effect " + id + "."};
    return it->second;
}
uint32_t Engine::paramIndex(FxEntry& e, const json& p) {
    const json& id = jget(p, "param");
    if (id.is_string()) {
        auto it = e.byId.find(id.get<std::string>());
        if (it != e.byId.end()) return it->second;
        throw ApiError{"no_param", e.rt->plug->desc().name + " has no parameter " + id.get<std::string>() + "."};
    }
    double i = jnum(p, "index", -1);
    for (auto& q : e.params) if ((double)q.index == i) return q.index;
    throw ApiError{"no_param", e.rt->plug->desc().name + " has no such parameter."};
}
json Engine::paramJson(FxEntry& e, uint32_t i, double v) {
    std::string id;
    for (auto& q : e.params) if (q.index == i) id = q.id;
    return {{"index", i}, {"param", id}, {"value", v}, {"text", e.rt->plug->paramText(i, v)}};
}
void Engine::refreshFx(FxEntry& e, bool params) {
    IPlugin& p = *e.rt->plug;
    if (params) {
        e.params = p.params();
        e.byId.clear();
        for (auto& q : e.params) e.byId[q.id] = q.index;
        for (auto& t : tracks_) if (t->id == e.track) t->clanes.reset();
    }
    std::string m = p.microtuning();
    e.rt->bendAsCc = m == "none" || m == "mono";
    if (p.latency() != e.latency) e.latency = p.latency();
    touch();
}
static json tuningJson(IPlugin& p) {
    return {{"microtuning", p.microtuning()}, {"route", p.tuning()}, {"verified", p.tuningVerified()}, {"routes", p.tuningRoutes()}, {"bendRange", p.bendRange()}};
}

json Engine::fxAdd(const json& p) {
    requireIdle();
    TrackDef& t = track(p);
    std::string id = jstr(p, "fx");
    if (id.empty()) throw ApiError{"bad_params", "An effect needs an id."};
    if (fx_.count(id)) throw ApiError{"exists", "There already is an effect " + id + "."};
    PluginDesc d = descFromJson(jget(p, "desc").is_object() ? jget(p, "desc") : p);
    std::string err;
    std::shared_ptr<IPlugin> plug;
    if (d.format == "builtin") {
        auto u = createBuiltin(d.uid, err);
        if (u && !d.path.empty()) if (auto* b = dynamic_cast<Builtin*>(u.get())) if (b->takesFile() && !b->setFile(d.path, err)) throw ApiError{"load_failed", err};
        plug = std::move(u);
    } else if (d.format == "test" && gTestPlugin) {
        plug = gTestPlugin(d);
    } else {
        plug = createPlugin(d, jbool(p, "isolated", false), err);
    }
    if (!plug) throw ApiError{"load_failed", err.empty() ? "The plug-in could not be loaded." : err};
    std::string state = jstr(p, "state");
    std::string warning;
    if (!state.empty()) {
        std::vector<uint8_t> b;
        if (!b64decode(state, b) || !plug->loadState(b.data(), b.size())) warning = "The saved settings of " + plug->desc().name + " could not be restored.";
    }
    if (!plug->prepare(rate_, kMaxBlock, err)) throw ApiError{"load_failed", err.empty() ? "The plug-in refused to start." : err};
    auto e = std::make_shared<FxEntry>();
    e->id = id;
    e->track = t.id;
    e->rt = std::make_shared<FxRt>();
    e->rt->id = id;
    e->rt->plug = plug;
    e->rt->instrument = plug->desc().instrument;
    fx_[id] = e;
    double at = jnum(p, "index", (double)t.fx.size());
    t.fx.insert(t.fx.begin() + (long)clamp(at, 0.0, (double)t.fx.size()), e);
    e->latency = plug->latency();
    refreshFx(*e, true);
    json r = tuningJson(*plug);
    r["name"] = plug->desc().name;
    r["latency"] = e->latency;
    r["params"] = e->params.size();
    r["hasEditor"] = plug->hasEditor();
    r["instrument"] = e->rt->instrument;
    r["warnings"] = warning.empty() ? json::array() : json::array({warning});
    return r;
}
json Engine::fxRemove(const json& p) {
    auto e = fx(p);
    if (e->editorOpen) e->rt->plug->closeEditor();
    for (auto& t : tracks_) t->fx.erase(std::remove(t->fx.begin(), t->fx.end(), e), t->fx.end());
    fx_.erase(e->id);
    touch();
    return json::object();
}
json Engine::fxMove(const json& p) {
    auto e = fx(p);
    TrackDef* to = nullptr;
    if (p.contains("track")) to = &track(p);
    for (auto& t : tracks_) {
        auto it = std::find(t->fx.begin(), t->fx.end(), e);
        if (it == t->fx.end()) continue;
        if (!to) to = t.get();
        t->fx.erase(it);
        t->clanes.reset();
        break;
    }
    if (!to) return json::object();
    to->fx.insert(to->fx.begin() + (long)clamp(jnum(p, "index", 0), 0.0, (double)to->fx.size()), e);
    to->clanes.reset();
    e->track = to->id;
    touch();
    return json::object();
}
json Engine::fxBypass(const json& p) {
    auto e = fx(p);
    e->rt->bypass = jbool(p, "on", true);
    return {{"on", e->rt->bypass.load()}};
}
json Engine::fxParams(const json& p) {
    auto e = fx(p);
    std::string find = jstr(p, "find");
    auto low = [](std::string s) { for (auto& c : s) c = (char)tolower((unsigned char)c); return s; };
    find = low(find);
    size_t from = (size_t)std::max(0.0, jnum(p, "from", 0)), count = (size_t)std::max(0.0, jnum(p, "count", 1e6)), seen = 0;
    json a = json::array();
    for (auto& q : e->params) {
        if (q.hidden) continue;
        if (!find.empty() && low(q.name).find(find) == std::string::npos && low(q.group).find(find) == std::string::npos) continue;
        if (seen++ < from || a.size() >= count) continue;
        double v = e->rt->plug->getParam(q.index);
        a.push_back({{"index", q.index}, {"id", q.id}, {"name", q.name}, {"unit", q.unit}, {"group", q.group}, {"def", q.def}, {"steps", q.steps},
                     {"automatable", q.automatable}, {"readOnly", q.readOnly}, {"bypass", q.bypass}, {"value", v}, {"text", e->rt->plug->paramText(q.index, v)}});
    }
    json r = tuningJson(*e->rt->plug);
    r["params"] = a;
    r["total"] = seen;
    return r;
}
json Engine::fxParam(const json& p) {
    auto e = fx(p);
    uint32_t i = paramIndex(*e, p);
    IPlugin& q = *e->rt->plug;
    double v;
    if (jget(p, "text").is_string()) {
        if (!q.textToParam(i, jstr(p, "text"), v)) throw ApiError{"bad_value", "The value was not understood: " + jstr(p, "text")};
        q.setParam(i, clamp(v, 0.0, 1.0));
    } else if (jget(p, "value").is_number()) {
        v = clamp(jnum(p, "value", 0), 0.0, 1.0);
        q.setParam(i, v);
    } else {
        v = q.getParam(i);
    }
    if (auto* b = dynamic_cast<Builtin*>(&q)) b->settled();
    return paramJson(*e, i, clamp(v, 0.0, 1.0));
}
json Engine::fxTuning(const json& p) {
    auto e = fx(p);
    IPlugin& q = *e->rt->plug;
    std::string route = jstr(p, "route");
    if (route == "auto" && q.desc().format != "builtin") {
        requireIdle();
        PluginDesc d = HostGlue::measure(q.desc());
        if (!d.tuning.empty()) q.setTuning(d.tuning);
        q.setBendRange(d.bendRange);
        refreshFx(*e, false);
        json r = tuningJson(q);
        r["verified"] = d.tuningVerified;
        return r;
    }
    if (!route.empty() && route != "auto" && route != q.tuning()) {
        if (!q.setTuning(route)) throw ApiError{"bad_route", q.desc().name + " cannot be tuned that way."};
        refreshFx(*e, false);
    }
    if (jget(p, "bendRange").is_number()) q.setBendRange(clamp(jnum(p, "bendRange", 2), 1.0, 96.0));
    return tuningJson(q);
}
json Engine::fxPresets(const json& p) {
    auto e = fx(p);
    return {{"presets", e->rt->plug->presets()}, {"current", e->rt->plug->currentPreset()}};
}
json Engine::fxPreset(const json& p) {
    auto e = fx(p);
    IPlugin& q = *e->rt->plug;
    auto names = q.presets();
    int i = (int)jnum(p, "index", -1);
    if (jget(p, "name").is_string()) for (size_t k = 0; k < names.size(); ++k) if (names[k] == jstr(p, "name")) i = (int)k;
    if (!q.loadPreset(i)) throw ApiError{"no_preset", q.desc().name + " has no such preset."};
    refreshFx(*e, false);
    return {{"index", i}, {"name", i >= 0 && (size_t)i < names.size() ? names[(size_t)i] : ""}};
}
json Engine::fxState(const json& p) {
    auto e = fx(p);
    std::vector<uint8_t> b;
    IPlugin& q = *e->rt->plug;
    if (jget(p, "data").is_string()) {
        // A built-in may exchange its samples here, so it must not be playing.
        bool own = q.desc().format == "builtin";
        if (own) requireIdle();
        if (own) proc_->suspend(true);
        bool ok = b64decode(jstr(p, "data"), b) && q.loadState(b.data(), b.size());
        if (own) proc_->suspend(false);
        if (!ok) throw ApiError{"bad_state", q.desc().name + " did not accept these settings."};
        refreshFx(*e, true);
        return json::object();
    }
    if (!q.saveState(b)) throw ApiError{"no_state", q.desc().name + " did not give its settings."};
    return {{"data", b64encode(b)}};
}
json Engine::fxFile(const json& p) {
    auto e = fx(p);
    auto* b = dynamic_cast<Builtin*>(e->rt->plug.get());
    if (!b || !b->takesFile()) throw ApiError{"bad_params", e->rt->plug->desc().name + " does not use a file."};
    if (p.contains("file")) {
        std::string err;
        // The instrument swaps its samples, so it must not be playing.
        if (render_) requireIdle();
        proc_->suspend(true);
        bool ok = b->setFile(jstr(p, "file"), err);
        proc_->suspend(false);
        if (!ok) throw ApiError{"load_failed", err};
        refreshFx(*e, true);
    }
    return {{"file", b->file()}, {"presets", b->presets().size()}, {"current", b->currentPreset()}};
}
json Engine::fxEditor(const json& p) {
    auto e = fx(p);
    IPlugin& q = *e->rt->plug;
    bool open = jbool(p, "open", true);
    if (open && !q.hasEditor()) throw ApiError{"no_editor", q.desc().name + " has no window of its own."};
    if (open) {
        if (!q.openEditor(jstr(p, "title", q.desc().name))) throw ApiError{"no_editor", "The window of " + q.desc().name + " could not be opened."};
    } else {
        q.closeEditor();
    }
    e->editorOpen = open;
    return {{"open", open}};
}
json Engine::fxMeter(const json& p) { return {{"reductionDb", fx(p)->rt->plug->reductionDb()}}; }

void Engine::pollPlugins() {
    int64_t now = nowNs();
    for (auto& kv : fx_) {
        FxEntry& e = *kv.second;
        IPlugin& q = *e.rt->plug;
        PluginEvent v{};
        for (int guard = 0; guard < 2000 && q.pollEvent(v); ++guard) {
            switch (v.type) {
            case PluginEvent::ParamEdited: e.pending[v.index] = v.value; break;
            case PluginEvent::ParamsChanged: refreshFx(e, true); emit_({{"ev", "fx.reload"}, {"fx", e.id}}); break;
            case PluginEvent::LatencyChanged: e.latency = q.latency(); touch(); break;
            case PluginEvent::EditorClosed: e.editorOpen = false; emit_({{"ev", "fx.editor"}, {"fx", e.id}, {"open", false}}); break;
            case PluginEvent::Crashed: break;  // alive() says it below
            case PluginEvent::Notice: emit_({{"ev", "fx.notice"}, {"fx", e.id}, {"name", q.desc().name}, {"code", v.text}}); refreshFx(e, false); break;
            case PluginEvent::StateDirty: emit_({{"ev", "fx.dirty"}, {"fx", e.id}}); break;
            }
        }
        if (!e.crashed && !q.alive()) {
            e.crashed = true;
            e.editorOpen = false;
            e.rt->dead = true;
            emit_({{"ev", "fx.crashed"}, {"fx", e.id}, {"name", q.desc().name}, {"track", e.track}});
        }
        if (e.rt->bad.exchange(false) && !e.crashed) {
            emit_({{"ev", "log"}, {"text", q.desc().name + " produced invalid sound and was reset."}, {"fx", e.id}});
            q.reset();
        }
        for (auto it = e.pending.begin(); it != e.pending.end();) {
            int64_t& last = e.lastSent[it->first];
            if (now - last < 100000000) { ++it; continue; }
            last = now;
            json j = paramJson(e, it->first, it->second);
            j["ev"] = "fx.changed";
            j["fx"] = e.id;
            emit_(j);
            it = e.pending.erase(it);
        }
    }
}

// ---- files -------------------------------------------------------------------

json Engine::fileInfo(const json& p) {
    std::string err;
    auto d = Decoder::open(jstr(p, "file"), err);
    if (!d) throw ApiError{"bad_file", err};
    return {{"rate", d->rate}, {"channels", d->channels}, {"seconds", (double)d->frames / d->rate}, {"frames", d->frames}};
}
json Engine::filePeaks(const json& p) {
    std::string err;
    auto d = Decoder::open(jstr(p, "file"), err);
    if (!d) throw ApiError{"bad_file", err};
    int n = (int)clamp(jnum(p, "buckets", 100), 1.0, 20000.0);
    std::vector<float> pk((size_t)n), b((size_t)(4096 * d->channels));
    int64_t at = 0;
    for (;;) {
        int64_t m = d->read(b.data(), 4096);
        if (m <= 0) break;
        for (int64_t i = 0; i < m; ++i) {
            size_t k = (size_t)clamp<int64_t>((at + i) * n / std::max<int64_t>(1, d->frames), 0, n - 1);
            for (int c = 0; c < d->channels; ++c) pk[k] = std::max(pk[k], std::fabs(b[(size_t)(i * d->channels + c)]));
        }
        at += m;
    }
    json a = json::array();
    for (float v : pk) a.push_back(std::round(gainToDb(v) * 10) / 10);
    return {{"buckets", a}, {"seconds", (double)d->frames / d->rate}};
}
json Engine::fileAnalyse(const json& p) {
    std::string err;
    std::vector<float> x;
    int ch = 0;
    double rate = 0;
    if (!loadAudio(jstr(p, "file"), x, ch, rate, err, (int64_t)60 * 60 * 48000)) throw ApiError{"bad_file", err};
    std::vector<float> m(x.size() / (size_t)ch);
    for (size_t i = 0; i < m.size(); ++i) { float s = 0; for (int c = 0; c < ch; ++c) s += x[i * (size_t)ch + (size_t)c]; m[i] = s / (float)ch; }
    Analysis a = analyseAudio(m, rate, jnum(p, "threshold", -50));
    json sil = json::array(), pit = json::array();
    for (auto& s : a.silence) sil.push_back({s.first, s.second});
    for (auto& s : a.pitch) pit.push_back({{"start", s.start}, {"end", s.end}, {"hz", s.hz}, {"key", s.key}, {"cents", s.cents}});
    return {{"onsets", a.onsets}, {"silence", sil}, {"pitch", pit}, {"seconds", (double)m.size() / rate}, {"hz", a.hz}, {"peak", a.peakDb}};
}

}  // namespace mq
