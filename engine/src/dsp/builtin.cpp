#include "builtin.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "json.hpp"

namespace mq {

std::string spokenNumber(double v) {
    double a = std::fabs(v);
    char b[40];
    snprintf(b, sizeof b, a >= 100 ? "%.0f" : a >= 10 ? "%.1f" : "%.2f", v);
    std::string s = b;
    if (s.find('.') != std::string::npos) {
        while (s.back() == '0') s.pop_back();
        if (s.back() == '.') s.pop_back();
    }
    return s == "-0" ? "0" : s;
}

double ParamSpec::toValue(double n) const {
    n = clamp(n, 0.0, 1.0);
    switch (kind) {
    case Log: return lo * std::pow(hi / lo, n);
    case Choice: return std::floor(n * (double)(choices.size() - 1) + 0.5);
    case Switch: return n >= 0.5 ? 1 : 0;
    default: return lo + (hi - lo) * n;
    }
}
double ParamSpec::toNorm(double v) const {
    switch (kind) {
    case Log: return clamp(std::log(std::max(v, lo) / lo) / std::log(hi / lo), 0.0, 1.0);
    case Choice: return clamp(v / (double)(choices.size() - 1), 0.0, 1.0);
    case Switch: return v >= 0.5 ? 1 : 0;
    default: return clamp((v - lo) / (hi - lo), 0.0, 1.0);
    }
}
std::string ParamSpec::text(double n) const {
    double v = toValue(n);
    if (kind == Choice) return choices[(size_t)v];
    if (kind == Switch) return v > 0 ? "on" : "off";
    std::string s = spokenNumber(v);
    return *unit ? s + " " + unit : s;
}
bool ParamSpec::parse(const std::string& s, double& n) const {
    std::string t;
    for (char c : s) if (!t.empty() || c != ' ') t += (char)tolower((unsigned char)c);
    while (!t.empty() && t.back() == ' ') t.pop_back();
    if (t.empty()) return false;
    if (kind == Choice) {
        for (int pass = 0; pass < 2; ++pass)
            for (size_t i = 0; i < choices.size(); ++i) {
                std::string c = choices[i];
                for (auto& x : c) x = (char)tolower((unsigned char)x);
                if (pass ? c.compare(0, t.size(), t) == 0 : c == t) { n = toNorm((double)i); return true; }
            }
    }
    if (kind == Switch) {
        if (t == "on" || t == "yes" || t == "true") { n = 1; return true; }
        if (t == "off" || t == "no" || t == "false") { n = 0; return true; }
    }
    for (auto& c : t) if (c == ',') c = '.';
    char* e = nullptr;
    double v = strtod(t.c_str(), &e);
    if (e == t.c_str() || !std::isfinite(v)) return false;
    while (*e == ' ') ++e;
    if (!strcmp(unit, "Hz") && *e == 'k') v *= 1000;
    if (!strcmp(unit, "ms") && *e == 's') v *= 1000;
    n = toNorm(v);
    return true;
}

Builtin::Builtin(const char* uid, const char* name, const char* category, bool instrument, std::vector<ParamSpec> spec, std::vector<PresetSpec> presets)
    : spec_(std::move(spec)), presetSpec_(std::move(presets)), value_(new std::atomic<double>[spec_.size() + 1]), cur_(spec_.size() + 1) {
    desc_.format = "builtin";
    desc_.uid = uid;
    desc_.name = name;
    desc_.vendor = "Maqamusic";
    desc_.version = "4.0";
    desc_.category = category;
    desc_.instrument = instrument;
    desc_.effect = !instrument;
    desc_.bits = sizeof(void*) * 8;
    desc_.tuning = instrument ? "expression" : "none";
    desc_.tuningVerified = instrument;
    for (size_t i = 0; i < spec_.size(); ++i) value_[i] = spec_[i].toNorm(spec_[i].def);
    if (!presetSpec_.empty()) loadPreset(0);
    for (size_t i = 0; i < spec_.size(); ++i) cur_[i] = (float)spec_[i].toValue(value_[i]);
}
bool Builtin::prepare(double sampleRate, int maxFrames, std::string&) {
    sr_ = sampleRate;
    maxFrames_ = maxFrames;
    for (size_t i = 0; i < spec_.size(); ++i) cur_[i] = (float)spec_[i].toValue(value_[i]);
    setup();
    changed();
    clear();
    return true;
}
std::vector<ParamInfo> Builtin::params() {
    std::vector<ParamInfo> v;
    for (size_t i = 0; i < spec_.size(); ++i) {
        const ParamSpec& s = spec_[i];
        ParamInfo p;
        p.index = (uint32_t)i;
        p.id = s.id; p.name = s.name; p.unit = s.unit; p.group = s.group;
        p.def = s.toNorm(s.def);
        p.steps = s.kind == ParamSpec::Choice ? (int)s.choices.size() - 1 : s.kind == ParamSpec::Switch ? 1 : 0;
        v.push_back(p);
    }
    return v;
}
void Builtin::setParam(uint32_t i, double v) {
    if (i >= spec_.size() || !std::isfinite(v)) return;
    value_[i].store(clamp(v, 0.0, 1.0), std::memory_order_relaxed);
    dirty_.store(true, std::memory_order_release);
}
std::vector<std::string> Builtin::presets() {
    std::vector<std::string> v;
    for (auto& p : presetSpec_) v.push_back(p.name);
    return v;
}
bool Builtin::loadPreset(int i) {
    if (i < 0 || (size_t)i >= presetSpec_.size()) return false;
    preset_ = i;
    for (size_t k = 0; k < spec_.size(); ++k) {
        double v = spec_[k].def;
        for (auto& p : presetSpec_[(size_t)i].values) if (!strcmp(p.first, spec_[k].id)) v = p.second;
        value_[k].store(spec_[k].toNorm(v), std::memory_order_relaxed);
    }
    dirty_.store(true, std::memory_order_release);
    return true;
}
bool Builtin::saveState(std::vector<uint8_t>& out) {
    nlohmann::json j, p = nlohmann::json::object();
    // Real values, so a later version may widen a range without harm.
    for (size_t i = 0; i < spec_.size(); ++i) p[spec_[i].id] = spec_[i].toValue(value_[i].load());
    j["params"] = p;
    j["preset"] = preset_;
    if (takesFile()) j["file"] = file();
    std::string s = j.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace);
    out.assign(s.begin(), s.end());
    return true;
}
bool Builtin::loadState(const uint8_t* d, size_t n) {
    auto j = nlohmann::json::parse(d, d + n, nullptr, false);
    if (!j.is_object()) return false;
    if (takesFile() && j.contains("file") && j["file"].is_string()) {
        std::string err, f = j["file"];
        if (f != file()) setFile(f, err);
    }
    if (j.contains("preset") && j["preset"].is_number_integer()) loadPreset(j["preset"].get<int>());
    if (j.contains("params") && j["params"].is_object())
        for (size_t i = 0; i < spec_.size(); ++i) {
            auto it = j["params"].find(spec_[i].id);
            if (it != j["params"].end() && it->is_number()) setParam((uint32_t)i, spec_[i].toNorm(it->get<double>()));
        }
    return true;
}
void Builtin::refresh() {
    if (!dirty_.exchange(false, std::memory_order_acquire)) return;
    bool diff = false;
    for (size_t i = 0; i < spec_.size(); ++i) {
        float v = (float)spec_[i].toValue(value_[i].load(std::memory_order_relaxed));
        diff |= v != cur_[i];
        cur_[i] = v;
    }
    if (diff) changed();
}
void Builtin::process(const ProcessData& d) noexcept {
    ti_ = d.transport;
    int at = 0, ni = 0, pi = 0, ci = 0;
    while (at < d.frames || ni < d.noteCount) {
        for (; pi < d.paramCount && d.params[pi].frame <= at; ++pi) setParam(d.params[pi].index, d.params[pi].value);
        refresh();
        for (; ci < d.ccCount && d.ccs[ci].frame <= at; ++ci) cc(d.ccs[ci].cc, d.ccs[ci].value);
        for (; ni < d.noteCount && d.notes[ni].frame <= at; ++ni) note(d.notes[ni]);
        if (at >= d.frames) break;
        int to = d.frames;
        if (ni < d.noteCount) to = std::min(to, (int)d.notes[ni].frame);
        if (pi < d.paramCount) to = std::min(to, (int)d.params[pi].frame);
        if (ci < d.ccCount) to = std::min(to, (int)d.ccs[ci].frame);
        const float* in[2] = {d.in[0] + at, d.in[1] + at};
        const float* side[2] = {d.inCh >= 4 ? d.in[2] + at : nullptr, d.inCh >= 4 ? d.in[3] + at : nullptr};
        float* out[2] = {d.out[0] + at, d.out[1] + at};
        render(in, d.inCh >= 4 ? side : nullptr, out, to - at);
        at = to;
    }
}

}  // namespace mq
