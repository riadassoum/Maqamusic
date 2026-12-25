#include "host/host.h"
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include "host/base.h"
#include "host/descjson.h"
#include "host/editor.h"
#include "host/process.h"
#ifdef _WIN32
#include <windows.h>
#include <ole2.h>
#include <shellapi.h>
#else
#include <thread>
#endif

namespace mq::host {
namespace {
std::atomic<std::thread::id> gMain{std::thread::id()};
std::recursive_mutex gListM;
std::vector<HostedPlugin*> gList;
std::string gExe[2];

int bitsOf(const PluginDesc& d, std::string& err) {
    auto info = inspectBinary(d.format == "vst3" ? vst3Binary(d.path) : d.path);
    if (!info.valid) {
        err = statPath(d.path).exists ? "this file is not a plug-in for this computer" : "the plug-in file is gone";
        return 0;
    }
    if (info.machine != "x64" && info.machine != "x86" && info.machine != "native") { err = "made for another kind of processor"; return 0; }
    return info.bits;
}
}  // namespace

void markMainThread() { gMain = std::this_thread::get_id(); }
bool isMainThread() { return gMain.load() == std::this_thread::get_id() || gMain.load() == std::thread::id(); }

void addHosted(HostedPlugin* p) { std::lock_guard<std::recursive_mutex> l(gListM); gList.push_back(p); }
void removeHosted(HostedPlugin* p) { std::lock_guard<std::recursive_mutex> l(gListM); gList.erase(std::remove(gList.begin(), gList.end(), p), gList.end()); }

void idle() {
    pumpMessages();
    std::lock_guard<std::recursive_mutex> l(gListM);
    auto now = gList;  // a callback may close plug-ins
    for (auto* p : now) if (std::find(gList.begin(), gList.end(), p) != gList.end()) p->onIdle();
}

void init() {
    markMainThread();
#ifdef _WIN32
    static bool done = false;
    if (done) return;
    done = true;
    // Drag and drop and file dialogs inside plug-ins need a single-threaded apartment.
    OleInitialize(nullptr);
    auto user = GetModuleHandleW(L"user32.dll");
    using SetCtx = BOOL(WINAPI*)(HANDLE);
    if (auto f = reinterpret_cast<SetCtx>(reinterpret_cast<void*>(GetProcAddress(user, "SetProcessDpiAwarenessContext")))) f(reinterpret_cast<HANDLE>(-4));
    else SetProcessDPIAware();
#endif
}

void waitMain(int ms, void* wake) {
#ifdef _WIN32
    HANDLE h = wake;
    MsgWaitForMultipleObjectsEx(wake ? 1 : 0, &h, DWORD(std::max(0, ms)), QS_ALLINPUT, MWMO_INPUTAVAILABLE);
#else
    std::this_thread::sleep_for(std::chrono::milliseconds(ms));
#endif
}

void setBridgeExecutable(int bits, const std::string& path) { gExe[bits == 32] = path; }
std::string engineFor(int bits) {
    if (!gExe[bits == 32].empty()) return gExe[bits == 32];
    if (bits == int(sizeof(void*) * 8)) return selfPath();
    std::string dir = dirName(selfPath());
    return joinPath(dir, bits == 32 ? "maqamengine32.exe" : "maqamengine.exe");
}

bool probeFile(const std::string& path, std::vector<PluginDesc>& out, std::string& err) {
    if (endsWithNoCase(path, ".vst3")) return probeVst3(path, out, err);
    if (endsWithNoCase(path, ".clap")) return probeClap(path, out, err);
    return probeVst2(path, out, err);
}

static std::unique_ptr<IPlugin> createHere(const PluginDesc& d, std::string& err) {
    if (d.format == "vst3") return createVst3(d, err);
    if (d.format == "clap") return createClap(d, err);
    if (d.format == "vst2") return createVst2(d, err);
    err = "unknown plug-in format";
    return nullptr;
}

#ifdef _WIN32
static LONG WINAPI onCrash(EXCEPTION_POINTERS*) { TerminateProcess(GetCurrentProcess(), 3); return EXCEPTION_EXECUTE_HANDLER; }
// A process that hosts someone else's code ends quietly and at once when that
// code crashes: no error box, no debugger.
void crashQuietly() {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    SetUnhandledExceptionFilter(onCrash);
}
#endif

static int probeMain(const std::string& path) {
    init();
#ifdef _WIN32
    crashQuietly();
#endif
    // Plug-ins may print to stdout; answers are the lines with this prefix.
    auto say = [](const nlohmann::json& j) { printf("\nMQPROBE %s\n", dump(j).c_str()); fflush(stdout); };
    std::vector<PluginDesc> found;
    std::string err;
    bool ok = probeFile(path, found, err);
    nlohmann::json list = nlohmann::json::array();
    for (auto& d : found) list.push_back(toJson(d));
    say({{"plugins", list}, {"error", ok ? "" : err}});
    // Naming itself is not enough: a plug-in that dies when created is no use.
    for (size_t i = 0; i < found.size() && i < 16; ++i) {
        say({{"index", i}, {"trying", true}});
        auto made = createHere(found[i], err);
        say({{"index", i}, {"trying", false}, {"error", made ? "" : err}});
        IPlugin* p = made.release();  // never destroyed: the process is about to end
        if (p && found[i].instrument && envVar("MAQAM_NO_TUNING").empty()) {
            for (int k = 0; k < 5; ++k) { idle(); waitMain(10); }
            auto m = measureTuningOf(*p);
            say({{"index", i}, {"tuning", m.tuning}, {"tuningVerified", m.tuningVerified}, {"bendRange", m.bendRange}});
        }
    }
    fflush(stdout);
#ifdef _WIN32
    // No orderly goodbye: plug-ins that crash while unloading would only add noise.
    TerminateProcess(GetCurrentProcess(), 0);
#endif
    _Exit(0);
}

int subcommand(int argc, char** argv) {
    if (argc < 2) return -1;
    std::string a = argv[1];
#ifdef _WIN32
    if (a == "--bridge") return bridgeMain(argc, argv);
#endif
    if (a == "--probe" && argc >= 3) {
        std::string path = argv[2];
#ifdef _WIN32
        int n = 0;  // argv is in the system code page; paths may not be
        if (auto w = CommandLineToArgvW(GetCommandLineW(), &n)) if (n >= 3) path = toUtf8(reinterpret_cast<char16_t*>(w[2]), 32768);
#endif
        return probeMain(path);
    }
    return -1;
}

}  // namespace mq::host

namespace mq {
std::unique_ptr<IPlugin> createPlugin(const PluginDesc& want, bool isolated, std::string& err) {
    using namespace host;
    PluginDesc d = want;
    if (d.format.empty()) d.format = endsWithNoCase(d.path, ".vst3") ? "vst3" : endsWithNoCase(d.path, ".clap") ? "clap" : "vst2";
    int bits = bitsOf(d, err);
    if (!bits) return nullptr;
#ifdef _WIN32
    if (isolated || bits != int(sizeof(void*) * 8))
        return withCopies(d, [bits](const PluginDesc& x, std::string& e) { return createBridged(x, bits, e); }, err);
#endif
    return withCopies(d, createHere, err);
}
}  // namespace mq
