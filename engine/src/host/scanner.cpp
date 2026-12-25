// Finds plug-ins. Every file is opened in a child process, so the worst a bad
// one can do is lose its own place in the list.
#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <set>
#include <thread>
#include "host/descjson.h"
#include "host/host.h"
#include "host/process.h"
#include "host/util.h"
#ifdef _WIN32
#include <windows.h>
#include <shlobj.h>
#else
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace mq::host {
using nlohmann::json;

#ifndef _WIN32
void setBridgeBuffered(bool) {}
ProbeResult runProbe(const std::string& exe, const std::string& path, int timeoutMs, int extraMs) {
    ProbeResult r;
    int fd[2];
    if (pipe(fd)) return r;
    pid_t pid = fork();
    if (pid == 0) {
        dup2(fd[1], 1);
        close(fd[0]);
        close(fd[1]);
        execl(exe.c_str(), exe.c_str(), "--probe", path.c_str(), nullptr);
        _exit(127);
    }
    close(fd[1]);
    r.started = pid > 0;
    std::string text;
    int64_t end = nowMs() + timeoutMs;
    for (;;) {
        pollfd p{fd[0], POLLIN, 0};
        int64_t left = end - nowMs();
        if (left <= 0) { r.timedOut = true; break; }
        if (poll(&p, 1, int(left)) <= 0) continue;
        char b[4096];
        ssize_t n = read(fd[0], b, sizeof b);
        if (n <= 0) break;
        text.append(b, size_t(n));
        for (size_t k; (k = text.find('\n')) != std::string::npos; text.erase(0, k + 1)) {
            std::string line = text.substr(0, k);
            if (line.compare(0, 8, "MQPROBE ")) continue;
            r.lines.push_back(line.substr(8));
            end = nowMs() + extraMs;
        }
    }
    close(fd[0]);
    if (pid > 0) { if (r.timedOut) kill(pid, SIGKILL); waitpid(pid, nullptr, 0); }
    return r;
}
std::vector<std::string> defaultFolders() { return {}; }
#else
std::vector<std::string> defaultFolders() {
    std::vector<std::string> v;
    auto add = [&](const std::string& s) {
        if (s.empty() || !statPath(s).dir) return;
        for (auto& x : v) if (lower(x) == lower(s)) return;
        v.push_back(s);
    };
    for (const char* e : {"ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"}) {
        std::string p = envVar(e);
        if (p.empty()) continue;
        add(p + "\\Common Files\\VST3");
        add(p + "\\Common Files\\CLAP");
        add(p + "\\Common Files\\VST2");
        add(p + "\\Common Files\\Steinberg\\VST2");
        add(p + "\\Steinberg\\VSTPlugins");
        add(p + "\\VSTPlugins");
        add(p + "\\VstPlugins");
    }
    std::string local = envVar("LOCALAPPDATA");
    if (!local.empty()) { add(local + "\\Programs\\Common\\VST3"); add(local + "\\Programs\\Common\\CLAP"); }
    std::string extra = envVar("CLAP_PATH");
    for (size_t k = 0; !extra.empty() && k != std::string::npos;) { size_t e = extra.find(';', k); add(extra.substr(k, e == std::string::npos ? e : e - k)); k = e == std::string::npos ? e : e + 1; }
    // Where VST 2 installers note the folder the user chose.
    for (HKEY root : {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE})
        for (REGSAM view : {KEY_WOW64_64KEY, KEY_WOW64_32KEY}) {
            HKEY k;
            if (RegOpenKeyExW(root, L"SOFTWARE\\VST", 0, KEY_READ | view, &k) != ERROR_SUCCESS) continue;
            wchar_t b[2048] = {};
            DWORD n = sizeof b - 2, type = 0;
            if (RegQueryValueExW(k, L"VSTPluginsPath", nullptr, &type, reinterpret_cast<BYTE*>(b), &n) == ERROR_SUCCESS && type == REG_SZ) add(toUtf8(reinterpret_cast<char16_t*>(b), 1024));
            RegCloseKey(k);
        }
    return v;
}
#endif

namespace {

// Raised whenever plug-ins have to be measured again.
constexpr int kCacheVersion = 2;

struct Item { std::string path, binary; FileStat st; int bits = 0; std::string reason; };

bool isVst2(const BinaryInfo& b) { return b.has("VSTPluginMain") || b.has("main") || b.has("MAIN"); }

void collect(const std::string& path, std::vector<Item>& out, std::set<std::string>& seen, int depth, const std::atomic<bool>& stop) {
    if (depth > 10 || stop) return;
    auto st = statPath(path);
    if (!st.exists) return;
    bool vst3 = endsWithNoCase(path, ".vst3"), clap = endsWithNoCase(path, ".clap");
    if (st.dir && !(vst3 && statPath(joinPath(path, "Contents")).dir)) {
        for (auto& f : listDir(path)) collect(f, out, seen, depth + 1, stop);
        return;
    }
#ifdef _WIN32
    bool vst2 = endsWithNoCase(path, ".dll");
#else
    bool vst2 = endsWithNoCase(path, ".so");
#endif
    if ((!vst3 && !clap && !vst2) || !seen.insert(lower(path)).second) return;
    Item it;
    it.path = path;
    it.binary = vst3 ? vst3Binary(path) : path;
    if (it.binary.empty()) { it.reason = "the bundle has no version for this computer"; out.push_back(it); return; }
    it.st = statPath(it.binary);
    auto info = inspectBinary(it.binary);
    it.bits = info.bits;
    // Plug-in folders are full of ordinary DLLs; those are not failures.
    if (vst2 && !isVst2(info)) return;
    if (!info.valid) it.reason = "this file is not a plug-in for this computer";
    else if (info.machine != "x64" && info.machine != "x86" && info.machine != "native") it.reason = "made for another kind of processor";
    out.push_back(it);
}

class ScannerImpl final : public Scanner {
    std::thread worker;
    std::atomic<bool> stop{false}, busy{false};
    std::mutex m;
    std::vector<Progress> progress;
    bool finished = false;
    std::vector<PluginDesc> found;
    std::vector<Failure> failed;

    void run(std::vector<std::string> paths, bool rescan, std::string cacheFile) {
        json cache = json::object();
        std::vector<uint8_t> raw;
        if (!cacheFile.empty() && readFile(cacheFile, raw)) {
            json j = json::parse(raw.begin(), raw.end(), nullptr, false);
            if (j.is_object() && j.value("version", 0) == kCacheVersion && j.contains("files") && j["files"].is_object()) cache = j["files"];
        }
        if (paths.empty()) paths = defaultFolders();
        std::vector<Item> items;
        std::set<std::string> seen;
        for (auto& p : paths) collect(p, items, seen, 0, stop);

        struct Out { std::vector<PluginDesc> plugins; std::string reason; };
        std::vector<Out> outs(items.size());
        std::mutex cm;
        std::atomic<size_t> next{0};
        std::atomic<int> done{0};
        auto save = [&] {
            if (cacheFile.empty()) return;
            std::string t = dump({{"version", kCacheVersion}, {"files", cache}});
            writeFileAtomic(cacheFile, t.data(), t.size());
        };
        auto work = [&] {
            for (size_t i; !stop && (i = next++) < items.size();) {
                auto& it = items[i];
                auto& o = outs[i];
                { std::lock_guard<std::mutex> l(m); progress.push_back({it.path, done, int(items.size())}); }
                bool hit = false;
                if (!it.reason.empty()) o.reason = it.reason;
                else {
                    {
                        std::lock_guard<std::mutex> l(cm);
                        auto c = cache.find(it.path);
                        if (!rescan && c != cache.end() && c->is_object() && c->value("size", uint64_t(0)) == it.st.size && c->value("mtime", int64_t(0)) == it.st.mtime) {
                            hit = true;
                            o.reason = c->value("error", "");
                            for (auto& x : (*c)["plugins"]) o.plugins.push_back(descFrom(x));
                        }
                    }
                    if (!hit) {
                        probe(it, o.plugins, o.reason);
                        if (stop) break;
                        json list = json::array();
                        for (auto& x : o.plugins) list.push_back(toJson(x));
                        std::lock_guard<std::mutex> l(cm);
                        cache[it.path] = {{"size", it.st.size}, {"mtime", it.st.mtime}, {"error", o.reason}, {"plugins", list}};
                    }
                }
                if (++done % 10 == 0 && !hit) { std::lock_guard<std::mutex> l(cm); save(); }
            }
        };
        // Two at a time: loading is mostly waiting for the disk.
        std::thread second(work);
        work();
        second.join();
        save();
        std::lock_guard<std::mutex> l(m);
        for (size_t i = 0; i < items.size(); ++i) {
            for (auto& p : outs[i].plugins) found.push_back(p);
            if (outs[i].plugins.empty() && !outs[i].reason.empty()) failed.push_back({items[i].path, outs[i].reason});
        }
        finished = true;
    }
    void probe(const Item& it, std::vector<PluginDesc>& plugins, std::string& reason) {
        std::string exe = engineFor(it.bits);
        if (!statPath(exe).exists) { reason = "the part that hosts 32-bit plug-ins is missing"; return; }
        auto r = runProbe(exe, it.path, timeoutMs, timeoutMs);
        if (!r.started) { reason = "the scanner could not be started"; return; }
        if (r.lines.empty()) { reason = r.timedOut ? "it did not answer in time" : "it crashed while being checked"; return; }
        json j = json::parse(r.lines[0], nullptr, false);
        if (!j.is_object()) { reason = "it gave no usable answer"; return; }
        reason = j.value("error", "");
        for (auto& x : j["plugins"]) plugins.push_back(descFrom(x));
        std::map<size_t, std::string> bad;
        for (size_t k = 1; k < r.lines.size(); ++k) {
            json t = json::parse(r.lines[k], nullptr, false);
            if (!t.is_object()) continue;
            size_t i = t.value("index", size_t(0));
            if (i >= plugins.size()) continue;
            if (t.value("trying", false)) bad[i] = r.timedOut ? "it did not answer in time" : "it crashed while being checked";
            else if (t.contains("trying")) { bad.erase(i); if (t.value("error", "") != "") bad[i] = t.value("error", ""); }
            else {
                plugins[i].tuning = t.value("tuning", "");
                plugins[i].tuningVerified = t.value("tuningVerified", false);
                plugins[i].bendRange = t.value("bendRange", 2.0);
            }
        }
        for (auto x = bad.rbegin(); x != bad.rend(); ++x) { reason = x->second; plugins.erase(plugins.begin() + int(x->first)); }
    }

public:
    ~ScannerImpl() override { stop = true; if (worker.joinable()) worker.join(); }
    bool start(std::vector<std::string> paths, bool rescan, const std::string& cacheFile) override {
        if (busy) return false;
        if (worker.joinable()) worker.join();
        busy = true;
        stop = false;
        finished = false;
        found.clear();
        failed.clear();
        progress.clear();
        worker = std::thread([=] { run(paths, rescan, cacheFile); });
        return true;
    }
    void cancel() override { stop = true; }
    bool running() const override { return busy; }
    void poll() override {
        std::vector<Progress> p;
        bool end = false;
        { std::lock_guard<std::mutex> l(m); p.swap(progress); end = finished; finished = false; }
        if (onProgress) for (auto& x : p) onProgress(x);
        if (end) {
            if (worker.joinable()) worker.join();
            busy = false;
            if (onDone) onDone(found, failed);
        }
    }
};

}  // namespace

std::unique_ptr<Scanner> Scanner::create() { return std::make_unique<ScannerImpl>(); }

}  // namespace mq::host
