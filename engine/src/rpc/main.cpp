// maqamengine: JSON lines in on stdin, out on stdout. See ARCHITECTURE.md.
#include <condition_variable>
#include <cstdio>
#include <cstring>
#include <deque>
#include <iostream>
#include "core/engine.h"
#include "core/hostglue.h"
#include "io/ring.h"
#ifdef _WIN32
#include <windows.h>
#include <shellapi.h>
#include <fcntl.h>
#include <io.h>
#else
#include <csignal>
#endif

using namespace mq;

namespace {

// The only thing that writes to stdout. The client may read slowly; nobody
// else waits for it.
class Writer {
public:
    Writer() : th_([this] { run(); }) {}
    void put(std::string s) {
        { std::lock_guard<std::mutex> g(m_); q_.push_back(std::move(s)); }
        cv_.notify_one();
    }
    void finish() {
        { std::lock_guard<std::mutex> g(m_); quit_ = true; }
        cv_.notify_one();
        th_.join();
    }
private:
    void run() {
        std::unique_lock<std::mutex> g(m_);
        for (;;) {
            cv_.wait(g, [&] { return quit_ || !q_.empty(); });
            if (q_.empty()) return;
            auto q = std::move(q_);
            q_.clear();
            g.unlock();
            for (auto& s : q) { fwrite(s.data(), 1, s.size(), stdout); fputc('\n', stdout); }
            fflush(stdout);
            g.lock();
        }
    }
    std::mutex m_;
    std::condition_variable cv_;
    std::deque<std::string> q_;
    bool quit_ = false;
    std::thread th_;
};

struct Request { json id, params; std::string method, error; bool live = false; };

struct Inbox {
    std::mutex m;
    std::condition_variable cv;
    std::deque<Request> q;
    std::atomic<bool> eof{false};
#ifdef _WIN32
    HANDLE wake = CreateEventW(nullptr, FALSE, FALSE, nullptr);
#endif
    void put(Request r) {
        { std::lock_guard<std::mutex> g(m); q.push_back(std::move(r)); }
        signal();
    }
    void signal() {
        cv.notify_one();
#ifdef _WIN32
        SetEvent(wake);
#endif
    }
    bool take(Request& r) {
        std::lock_guard<std::mutex> g(m);
        if (q.empty()) return false;
        r = std::move(q.front());
        q.pop_front();
        return true;
    }
    void wait(int ms) {
#ifdef _WIN32
        { std::lock_guard<std::mutex> g(m); if (!q.empty()) return; }
        HostGlue::waitMain(ms, wake);
#else
        std::unique_lock<std::mutex> g(m);
        cv.wait_for(g, std::chrono::milliseconds(ms), [&] { return !q.empty() || eof.load(); });
#endif
    }
};

bool readLine(std::string& s) {
    s.clear();
    char b[65536];
    while (fgets(b, sizeof b, stdin)) {
        s += b;
        if (!s.empty() && s.back() == '\n') return true;
    }
    return !s.empty();
}

std::string dump(const json& j) { return j.dump(-1, ' ', false, json::error_handler_t::replace); }

int engineMain() {
    Writer out;
    auto send = [&](const json& j) { out.put(dump(j)); };
    Inbox in;
    std::mutex gate;
    bool closing = false;
    {
        Engine engine(send);
        // Runs on the reader's thread and on the one behind the shared memory.
        auto handle = [&](std::string& line) {
            while (!line.empty() && (line.back() == '\n' || line.back() == '\r' || line.back() == ' ')) line.pop_back();
            if (line.empty()) return true;
            json j = json::parse(line, nullptr, false);
            Request r;
            if (!j.is_object()) {
                r.error = "The line is not a JSON object.";
            } else {
                r.id = jget(j, "id");
                r.method = jstr(j, "m");
                if (j.contains("p")) r.params = std::move(j["p"]);
                if (r.method.compare(0, 5, "live.") == 0) {
                    std::lock_guard<std::mutex> g(gate);
                    if (closing) return false;
                    if (engine.fastLive(r.method, r.params)) {
                        if (!r.id.is_null()) send({{"id", r.id}, {"ok", true}, {"r", json::object()}});
                        return true;
                    }
                    r.live = true;
                    engine.forwardedLive();
                }
            }
            in.put(std::move(r));
            return true;
        };
        NoteRing ring;
        std::thread reader([&] {
            std::string line;
            while (readLine(line)) if (!handle(line)) return;
            in.eof = true;
            in.signal();
            // A plug-in that hangs must not keep the engine alive after NVDA.
            std::this_thread::sleep_for(std::chrono::seconds(5));
            std::_Exit(0);
        });
        int64_t lastIdle = 0;
        while (!engine.wantsQuit()) {
            Request r;
            bool some = in.take(r);
            if (some) {
                json a = {{"id", r.id}, {"ok", true}};
                auto bad = [&](const std::string& code, const std::string& text) { a["ok"] = false; a["e"] = text; a["code"] = code; };
                try {
                    if (!r.error.empty()) bad("bad_json", r.error);
                    else if (r.method == "engine.ring") {
                        std::string why;
                        if (!ring.open(jstr(r.params, "name"), (size_t)jnum(r.params, "size", 65536), [&](std::string& l) { handle(l); }, why)) bad("ring_failed", why);
                        else a["r"] = json::object();
                    }
                    else a["r"] = engine.call(r.method, r.params);
                } catch (const ApiError& e) {
                    bad(e.code, e.text);
                } catch (const std::bad_alloc&) {
                    bad("memory", "There is not enough memory for this.");
                } catch (const std::exception& e) {
                    bad("internal", std::string("Unexpected error: ") + e.what());
                }
                if (r.live) engine.liveDone();
                if (!r.id.is_null() || !r.error.empty()) send(a);
            } else if (in.eof) {
                break;
            }
            int64_t now = nowNs();
            if (!some || now - lastIdle > 15000000) {
                try {
                    engine.idle();
                } catch (const std::exception& e) {
                    fprintf(stderr, "idle: %s\n", e.what());
                } catch (const ApiError& e) {
                    fprintf(stderr, "idle: %s\n", e.text.c_str());
                }
                lastIdle = nowNs();
            }
            if (!some) in.wait(10);
        }
        {
            // The reader may sit in a blocking read; it dies with the process.
            std::lock_guard<std::mutex> g(gate);
            closing = true;
        }
        ring.close();
        reader.detach();
        std::thread([] { std::this_thread::sleep_for(std::chrono::seconds(5)); std::_Exit(0); }).detach();
    }
    out.finish();
    fflush(stdout);
    std::_Exit(0);
}

}  // namespace

#ifdef _WIN32
static LONG WINAPI onCrash(EXCEPTION_POINTERS* e) {
    fprintf(stderr, "crash 0x%08lx at %p\n", e->ExceptionRecord->ExceptionCode, e->ExceptionRecord->ExceptionAddress);
    fflush(stderr);
    return EXCEPTION_EXECUTE_HANDLER;
}
#endif

int main(int argc, char** argv) {
    std::vector<std::string> args;
#ifdef _WIN32
    int wn = 0;
    if (LPWSTR* w = CommandLineToArgvW(GetCommandLineW(), &wn)) {
        for (int i = 0; i < wn; ++i) {
            int n = WideCharToMultiByte(CP_UTF8, 0, w[i], -1, nullptr, 0, nullptr, nullptr);
            std::string s((size_t)std::max(0, n - 1), '\0');
            if (n > 1) WideCharToMultiByte(CP_UTF8, 0, w[i], -1, &s[0], n, nullptr, nullptr);
            args.push_back(s);
        }
        LocalFree(w);
    }
    // A crash or a missing disk must never open a dialog nobody can see.
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    SetUnhandledExceptionFilter(onCrash);
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#else
    for (int i = 0; i < argc; ++i) args.push_back(argv[i]);
    signal(SIGPIPE, SIG_IGN);
#endif
    std::vector<char*> av;
    for (auto& a : args) av.push_back(&a[0]);
    av.push_back(nullptr);
    int r = HostGlue::subcommand((int)args.size(), av.data());
    if (r >= 0) return r;
    for (size_t i = 1; i < args.size(); ++i) {
        if (args[i] == "--log" && i + 1 < args.size()) {
#ifdef _WIN32
            int n = MultiByteToWideChar(CP_UTF8, 0, args[i + 1].c_str(), -1, nullptr, 0);
            std::wstring w((size_t)n, L'\0');
            MultiByteToWideChar(CP_UTF8, 0, args[i + 1].c_str(), -1, &w[0], n);
            if (!_wfreopen(w.c_str(), L"a", stderr)) return 2;
#else
            if (!freopen(args[i + 1].c_str(), "a", stderr)) return 2;
#endif
            setvbuf(stderr, nullptr, _IONBF, 0);
            ++i;
        } else if (args[i] == "--version") {
            printf("maqamengine 4.0\n");
            return 0;
        }
    }
    setvbuf(stdout, nullptr, _IOFBF, 1 << 16);
    return engineMain();
}
