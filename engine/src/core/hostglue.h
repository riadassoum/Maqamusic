// The few calls the core makes into src/host, with stand-ins for a build
// without it.
#pragma once
#include <functional>
#include <memory>
#include <string>
#include <vector>
#include "host/plugin.h"
#include "json.hpp"

namespace mq {

struct HostGlue {
    HostGlue();
    ~HostGlue();
    void init(std::function<void(const nlohmann::json&)> emit);
    void idle();
    std::vector<std::string> formats() const;
    bool scan(int job, std::vector<std::string> paths, bool rescan, const std::string& cache, std::string& err);
    void cancelScan();
    // Measures which tuning route plays exact quarter tones; slow.
    static PluginDesc measure(const PluginDesc& d);
    static int subcommand(int argc, char** argv);  // -1 = go on as the engine
    // Windows: sleeps until a message, the event or the timeout.
    static void waitMain(int ms, void* event);
    struct Impl;
    std::unique_ptr<Impl> p;
};

}  // namespace mq
