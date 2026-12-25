#pragma once
#include <json.hpp>
#include "host/plugin.h"

namespace mq::host {
inline nlohmann::json toJson(const PluginDesc& d) {
    return {{"format", d.format}, {"path", d.path}, {"uid", d.uid}, {"name", d.name}, {"vendor", d.vendor}, {"version", d.version}, {"category", d.category},
            {"instrument", d.instrument}, {"effect", d.effect}, {"bits", d.bits}, {"tuning", d.tuning}, {"tuningVerified", d.tuningVerified}, {"bendRange", d.bendRange}};
}
inline PluginDesc descFrom(const nlohmann::json& j) {
    PluginDesc d;
    d.format = j.value("format", "");
    d.path = j.value("path", "");
    d.uid = j.value("uid", "");
    d.name = j.value("name", "");
    d.vendor = j.value("vendor", "");
    d.version = j.value("version", "");
    d.category = j.value("category", "");
    d.instrument = j.value("instrument", false);
    d.effect = j.value("effect", false);
    d.bits = j.value("bits", 0);
    d.tuning = j.value("tuning", "");
    d.tuningVerified = j.value("tuningVerified", false);
    d.bendRange = j.value("bendRange", 2.0);
    return d;
}
inline std::string dump(const nlohmann::json& j) { return j.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace); }
}  // namespace mq::host
