#include "hostglue.h"
#include "engine.h"
#ifdef MQ_HAVE_HOST
#include "host/host.h"
#endif
#ifdef _WIN32
#include <windows.h>
#endif

namespace mq {

struct HostGlue::Impl {
    std::function<void(const nlohmann::json&)> emit;
#ifdef MQ_HAVE_HOST
    std::unique_ptr<host::Scanner> scanner;
#endif
};
HostGlue::HostGlue() : p(std::make_unique<Impl>()) {}
HostGlue::~HostGlue() = default;

#ifdef MQ_HAVE_HOST
void HostGlue::init(std::function<void(const nlohmann::json&)> emit) { p->emit = std::move(emit); host::init(); }
void HostGlue::idle() {
    host::idle();
    if (p->scanner) p->scanner->poll();
}
std::vector<std::string> HostGlue::formats() const { return {"vst3", "clap", "vst2"}; }
bool HostGlue::scan(int job, std::vector<std::string> paths, bool rescan, const std::string& cache, std::string& err) {
    if (!p->scanner) p->scanner = host::Scanner::create();
    if (!p->scanner) { err = "This build cannot scan for plug-ins."; return false; }
    if (p->scanner->running()) { err = "A scan is already running."; return false; }
    auto emit = p->emit;
    p->scanner->onProgress = [emit, job](const host::Scanner::Progress& x) { emit({{"ev", "scan.progress"}, {"job", job}, {"path", x.path}, {"done", x.done}, {"total", x.total}}); };
    p->scanner->onDone = [emit, job](const std::vector<PluginDesc>& v, const std::vector<host::Scanner::Failure>& f) {
        json a = json::array(), b = json::array();
        for (auto& d : v) a.push_back(descToJson(d));
        for (auto& x : f) b.push_back({{"path", x.path}, {"reason", x.reason}});
        emit({{"ev", "scan.done"}, {"job", job}, {"plugins", a}, {"failed", b}});
    };
    if (p->scanner->start(std::move(paths), rescan, cache)) return true;
    err = "The scan could not be started.";
    return false;
}
void HostGlue::cancelScan() { if (p->scanner) p->scanner->cancel(); }
PluginDesc HostGlue::measure(const PluginDesc& d) { return host::measureTuning(d); }
int HostGlue::subcommand(int argc, char** argv) { return host::subcommand(argc, argv); }
void HostGlue::waitMain(int ms, void* event) { host::waitMain(ms, event); }
#else
void HostGlue::init(std::function<void(const nlohmann::json&)> emit) { p->emit = std::move(emit); }
void HostGlue::idle() {}
std::vector<std::string> HostGlue::formats() const { return {}; }
bool HostGlue::scan(int job, std::vector<std::string>, bool, const std::string&, std::string&) {
    p->emit({{"ev", "scan.done"}, {"job", job}, {"plugins", nlohmann::json::array()}, {"failed", nlohmann::json::array()}});
    return true;
}
void HostGlue::cancelScan() {}
PluginDesc HostGlue::measure(const PluginDesc& d) { return d; }
int HostGlue::subcommand(int, char**) { return -1; }
void HostGlue::waitMain(int ms, void* event) {
#ifdef _WIN32
    HANDLE h = event;
    MsgWaitForMultipleObjects(h ? 1 : 0, &h, FALSE, (DWORD)ms, QS_ALLINPUT);
    MSG m;
    while (PeekMessageW(&m, nullptr, 0, 0, PM_REMOVE)) { TranslateMessage(&m); DispatchMessageW(&m); }
#endif
}
#endif

}  // namespace mq
