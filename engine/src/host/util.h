#pragma once
#include <cstdint>
#include <string>
#include <vector>

namespace mq::host {
uint64_t freeMemory();  // bytes of real memory nobody uses

std::u16string toUtf16(const std::string& s);
std::string toUtf8(const char16_t* s, size_t maxLen);
std::string trimmed(std::string s);
std::string lower(std::string s);
bool endsWithNoCase(const std::string& s, const char* suffix);
// Text from VST2 plug-ins has no declared encoding: keep valid UTF-8, otherwise
// read it in the system code page.
std::string fromUnknown(const char* s, size_t maxLen);

std::string joinPath(const std::string& a, const std::string& b);
std::string baseName(const std::string& path);   // without folder and extension
std::string dirName(const std::string& path);
bool readFile(const std::string& path, std::vector<uint8_t>& out);
bool writeFileAtomic(const std::string& path, const void* data, size_t size);
struct FileStat { bool exists = false, dir = false; uint64_t size = 0; int64_t mtime = 0; };
FileStat statPath(const std::string& path);
std::vector<std::string> listDir(const std::string& path);  // full paths, sorted
std::string selfPath();
std::string envVar(const char* name);

// What a DLL says about itself, read from the file without loading it.
struct BinaryInfo {
    bool valid = false, isDll = false;
    int bits = 0;
    std::string machine;                // "x86", "x64", "arm64", ...
    std::vector<std::string> exports;   // names
    bool has(const char* name) const;
};
BinaryInfo inspectBinary(const std::string& path);

// The binary inside a .vst3 bundle folder that suits this machine best: 64-bit
// first in a 64-bit engine, else the other. A plain file is returned unchanged.
std::string vst3Binary(const std::string& path);

// Loaded plug-in modules are never unloaded: many leave threads or window
// classes behind, and unloading under them crashes the process.
void* loadLibrary(const std::string& path, std::string& err);
void* findSymbol(void* lib, const char* name);

void logLine(const char* fmt, ...);
int64_t nowMs();

inline uint32_t be32(const uint8_t* p) { return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3]; }
inline void putBe32(std::vector<uint8_t>& v, uint32_t x) { for (int s = 24; s >= 0; s -= 8) v.push_back(uint8_t(x >> s)); }

}  // namespace mq::host
