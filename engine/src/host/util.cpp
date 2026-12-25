#include "host/util.h"
#include <algorithm>
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#ifdef _WIN32
#include <windows.h>
#else
#include <dlfcn.h>
#include <unistd.h>
#endif

namespace fs = std::filesystem;
namespace mq::host {

std::u16string toUtf16(const std::string& s) {
    std::u16string out;
    size_t i = 0;
    while (i < s.size()) {
        uint32_t c = uint8_t(s[i++]);
        int more = c < 0x80 ? 0 : (c & 0xE0) == 0xC0 ? 1 : (c & 0xF0) == 0xE0 ? 2 : (c & 0xF8) == 0xF0 ? 3 : -1;
        if (more < 0) { out += u'\uFFFD'; continue; }
        if (more) c &= 0x3F >> more;
        bool bad = false;
        for (int k = 0; k < more; ++k) {
            if (i >= s.size() || (uint8_t(s[i]) & 0xC0) != 0x80) { bad = true; break; }
            c = c << 6 | (uint8_t(s[i++]) & 0x3F);
        }
        if (bad || c > 0x10FFFF) { out += u'\uFFFD'; continue; }
        if (c >= 0x10000) { c -= 0x10000; out += char16_t(0xD800 + (c >> 10)); out += char16_t(0xDC00 + (c & 0x3FF)); }
        else out += char16_t(c);
    }
    return out;
}

std::string toUtf8(const char16_t* s, size_t maxLen) {
    std::string out;
    for (size_t i = 0; i < maxLen && s[i]; ++i) {
        uint32_t c = s[i];
        if (c >= 0xD800 && c < 0xDC00 && i + 1 < maxLen && s[i + 1] >= 0xDC00 && s[i + 1] < 0xE000)
            c = 0x10000 + ((c - 0xD800) << 10) + (s[++i] - 0xDC00);
        else if (c >= 0xD800 && c < 0xE000) c = 0xFFFD;
        if (c < 0x80) out += char(c);
        else if (c < 0x800) { out += char(0xC0 | c >> 6); out += char(0x80 | (c & 63)); }
        else if (c < 0x10000) { out += char(0xE0 | c >> 12); out += char(0x80 | (c >> 6 & 63)); out += char(0x80 | (c & 63)); }
        else { out += char(0xF0 | c >> 18); out += char(0x80 | (c >> 12 & 63)); out += char(0x80 | (c >> 6 & 63)); out += char(0x80 | (c & 63)); }
    }
    return out;
}

std::string trimmed(std::string s) {
    auto ws = [](char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n'; };
    while (!s.empty() && ws(s.back())) s.pop_back();
    size_t i = 0;
    while (i < s.size() && ws(s[i])) ++i;
    return s.substr(i);
}

std::string lower(std::string s) {
    for (auto& c : s) if (c >= 'A' && c <= 'Z') c += 32;
    return s;
}

bool endsWithNoCase(const std::string& s, const char* suffix) {
    size_t n = strlen(suffix);
    return s.size() >= n && lower(s.substr(s.size() - n)) == lower(suffix);
}

static bool validUtf8(const std::string& s) {
    for (size_t i = 0; i < s.size();) {
        uint8_t c = uint8_t(s[i++]);
        int more = c < 0x80 ? 0 : (c & 0xE0) == 0xC0 ? 1 : (c & 0xF0) == 0xE0 ? 2 : (c & 0xF8) == 0xF0 ? 3 : -1;
        if (more < 0) return false;
        while (more--) if (i >= s.size() || (uint8_t(s[i++]) & 0xC0) != 0x80) return false;
    }
    return true;
}

std::string fromUnknown(const char* p, size_t maxLen) {
    size_t len = 0;
    while (len < maxLen && p[len]) ++len;
    std::string s(p, len);
    if (!validUtf8(s)) {
#ifdef _WIN32
        std::vector<wchar_t> w(s.size() + 1);
        int n = MultiByteToWideChar(CP_ACP, 0, s.data(), int(s.size()), w.data(), int(w.size()));
        s = toUtf8(reinterpret_cast<char16_t*>(w.data()), size_t(std::max(n, 0)));
#else
        std::string t;
        for (char c : s) if (uint8_t(c) < 0x80) t += c; else { t += char(0xC0 | uint8_t(c) >> 6); t += char(0x80 | (c & 63)); }
        s = t;
#endif
    }
    return trimmed(s);
}

// ---- files ----

static fs::path P(const std::string& s) { return fs::u8path(s); }

std::string joinPath(const std::string& a, const std::string& b) { return (P(a) / P(b)).u8string(); }
std::string baseName(const std::string& p) { return P(p).stem().u8string(); }
std::string dirName(const std::string& p) { return P(p).parent_path().u8string(); }

static FILE* openFile(const std::string& path, const char* mode) {
#ifdef _WIN32
    auto w = toUtf16(path), m = toUtf16(mode);
    return _wfopen(reinterpret_cast<const wchar_t*>(w.c_str()), reinterpret_cast<const wchar_t*>(m.c_str()));
#else
    return fopen(path.c_str(), mode);
#endif
}

bool readFile(const std::string& path, std::vector<uint8_t>& out) {
    out.clear();
    if (statPath(path).dir) return false;
    FILE* f = openFile(path, "rb");
    if (!f) return false;
    std::vector<uint8_t> buf(65536);
    size_t n;
    while ((n = fread(buf.data(), 1, buf.size(), f)) > 0) out.insert(out.end(), buf.data(), buf.data() + n);
    bool ok = !ferror(f);
    fclose(f);
    return ok;
}

bool writeFileAtomic(const std::string& path, const void* data, size_t size) {
    std::string tmp = path + ".new";
    std::error_code ec;
    fs::create_directories(P(path).parent_path(), ec);
    FILE* f = openFile(tmp, "wb");
    if (!f) return false;
    bool ok = fwrite(data, 1, size, f) == size;
    ok = fclose(f) == 0 && ok;
    if (ok) { fs::rename(P(tmp), P(path), ec); ok = !ec; }
    if (!ok) fs::remove(P(tmp), ec);
    return ok;
}

FileStat statPath(const std::string& path) {
    FileStat st;
    std::error_code ec;
    auto s = fs::status(P(path), ec);
    if (ec || !fs::exists(s)) return st;
    st.exists = true;
    st.dir = fs::is_directory(s);
    if (!st.dir) st.size = fs::file_size(P(path), ec);
    st.mtime = int64_t(fs::last_write_time(P(path), ec).time_since_epoch().count());
    return st;
}

std::vector<std::string> listDir(const std::string& path) {
    std::vector<std::string> out;
    std::error_code ec;
    for (fs::directory_iterator it(P(path), fs::directory_options::skip_permission_denied, ec), end; !ec && it != end; it.increment(ec))
        out.push_back(it->path().u8string());
    std::sort(out.begin(), out.end());
    return out;
}

std::string selfPath() {
#ifdef _WIN32
    std::vector<wchar_t> buf(32768);
    DWORD n = GetModuleFileNameW(nullptr, buf.data(), DWORD(buf.size()));
    return toUtf8(reinterpret_cast<char16_t*>(buf.data()), n);
#else
    char buf[4096];
    ssize_t n = readlink("/proc/self/exe", buf, sizeof buf);
    return n > 0 ? std::string(buf, size_t(n)) : std::string();
#endif
}

std::string envVar(const char* name) {
#ifdef _WIN32
    auto n = toUtf16(name);
    const wchar_t* v = _wgetenv(reinterpret_cast<const wchar_t*>(n.c_str()));
    return v ? toUtf8(reinterpret_cast<const char16_t*>(v), 32768) : std::string();
#else
    const char* v = getenv(name);
    return v ? v : "";
#endif
}

// ---- reading DLL headers ----

bool BinaryInfo::has(const char* name) const { return std::find(exports.begin(), exports.end(), name) != exports.end(); }

namespace {
struct Reader {
    const std::vector<uint8_t>& d;
    bool ok = true;
    uint32_t u(size_t off, int n) {
        if (off > d.size() || d.size() - off < size_t(n)) { ok = false; return 0; }
        uint32_t v = 0;
        for (int i = n - 1; i >= 0; --i) v = v << 8 | d[off + size_t(i)];
        return v;
    }
    std::string str(size_t off) {
        std::string s;
        while (off < d.size() && d[off] && s.size() < 512) s += char(d[off++]);
        return s;
    }
};
}  // namespace

static BinaryInfo inspectPe(const std::vector<uint8_t>& d) {
    BinaryInfo bi;
    Reader r{d};
    size_t pe = r.u(0x3C, 4);
    if (!r.ok || r.u(pe, 4) != 0x4550 || !r.ok) return bi;
    uint32_t machine = r.u(pe + 4, 2), nsec = r.u(pe + 6, 2), optSize = r.u(pe + 20, 2), chars = r.u(pe + 22, 2);
    size_t opt = pe + 24;
    uint32_t magic = r.u(opt, 2);
    if (!r.ok) return bi;
    bi.valid = true;
    bi.isDll = chars & 0x2000;
    bi.machine = machine == 0x14C ? "x86" : machine == 0x8664 ? "x64" : machine == 0xAA64 ? "arm64" : machine == 0x1C4 ? "arm" : "unknown";
    bi.bits = magic == 0x20B ? 64 : 32;
    size_t dirs = opt + (magic == 0x20B ? 112 : 96);
    uint32_t expRva = r.u(dirs, 4);
    if (!r.ok || !expRva) return bi;
    size_t sec = opt + optSize;
    auto toOff = [&](uint32_t rva) -> size_t {
        for (uint32_t i = 0; i < nsec && i < 96; ++i) {
            size_t s = sec + i * 40;
            uint32_t vs = r.u(s + 8, 4), va = r.u(s + 12, 4), rs = r.u(s + 16, 4), rp = r.u(s + 20, 4);
            if (r.ok && rva >= va && rva - va < std::max(vs, rs)) return size_t(rp) + (rva - va);
        }
        return SIZE_MAX / 2;
    };
    size_t e = toOff(expRva);
    uint32_t nNames = r.u(e + 24, 4), namesRva = r.u(e + 32, 4);
    if (!r.ok) return bi;
    size_t names = toOff(namesRva);
    for (uint32_t i = 0; i < nNames && i < 65536; ++i) {
        uint32_t rva = r.u(names + i * 4, 4);
        if (!r.ok) break;
        auto s = r.str(toOff(rva));
        if (!s.empty()) bi.exports.push_back(s);
    }
    return bi;
}

BinaryInfo inspectBinary(const std::string& path) {
    BinaryInfo bi;
    std::vector<uint8_t> d;
    FILE* f = openFile(path, "rb");
    if (!f) return bi;
    uint8_t head[4] = {};
    size_t n = fread(head, 1, 4, f);
    fclose(f);
    if (n == 4 && head[0] == 'M' && head[1] == 'Z') { if (readFile(path, d)) bi = inspectPe(d); return bi; }
#ifndef _WIN32
    if (n == 4 && !memcmp(head, "\177ELF", 4)) {  // native test plug-ins: look the names up in the string table
        if (!readFile(path, d)) return bi;
        bi.valid = bi.isDll = true;
        bi.bits = d.size() > 4 && d[4] == 2 ? 64 : 32;
        bi.machine = "native";
        std::string all(d.begin(), d.end());
        for (const char* s : {"VSTPluginMain", "GetPluginFactory", "clap_entry"})
            if (all.find(std::string("\0", 1) + s + std::string("\0", 1)) != std::string::npos) bi.exports.push_back(s);
    }
#endif
    return bi;
}

std::string vst3Binary(const std::string& path) {
    if (!statPath(path).dir) return path;
    std::string contents = joinPath(path, "Contents");
#ifdef _WIN32
    const char* order64[] = {"x86_64-win", "x86-win"};
    const char* order32[] = {"x86-win", "x86_64-win"};
    auto order = sizeof(void*) == 8 ? order64 : order32;
    const char* ext = ".vst3";
#else
    const char* order[] = {"x86_64-linux", "i386-linux"};
    const char* ext = ".so";
#endif
    for (int i = 0; i < 2; ++i) {
        std::string dir = joinPath(contents, order[i]);
        std::string same = joinPath(dir, baseName(path) + ext);
        if (statPath(same).exists) return same;
        for (auto& f : listDir(dir)) if (endsWithNoCase(f, ext)) return f;  // renamed bundle
    }
    return {};
}

void* loadLibrary(const std::string& path, std::string& err) {
#ifdef _WIN32
    auto w = toUtf16(path);
    for (auto& c : w) if (c == u'/') c = u'\\';
    // Altered search path: the plug-in's own folder first, so its helper DLLs are found.
    HMODULE h = LoadLibraryExW(reinterpret_cast<const wchar_t*>(w.c_str()), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!h) {
        DWORD e = GetLastError();
        if (e == ERROR_MOD_NOT_FOUND) err = "a file this plug-in depends on is missing";
        else if (e == ERROR_BAD_EXE_FORMAT) err = "the file is damaged or made for another kind of processor";
        else if (e == ERROR_DLL_INIT_FAILED) err = "the plug-in refused to start";
        else err = "Windows could not load the file, error " + std::to_string(e);
    }
    return reinterpret_cast<void*>(h);
#else
    void* h = dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (!h) { const char* e = dlerror(); err = e ? e : "could not load the file"; }
    return h;
#endif
}

void* findSymbol(void* lib, const char* name) {
#ifdef _WIN32
    return reinterpret_cast<void*>(GetProcAddress(static_cast<HMODULE>(lib), name));
#else
    return dlsym(lib, name);
#endif
}

void logLine(const char* fmt, ...) {
    char buf[1024];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    fprintf(stderr, "host: %s\n", buf);
}

int64_t nowMs() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

uint64_t freeMemory() {
#ifdef _WIN32
    MEMORYSTATUSEX m{};
    m.dwLength = sizeof m;
    return GlobalMemoryStatusEx(&m) ? m.ullAvailPhys : ~uint64_t(0);
#else
    return ~uint64_t(0);
#endif
}

}  // namespace mq::host
