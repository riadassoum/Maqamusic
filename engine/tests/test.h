// A tiny test framework and helpers to drive the engine without a device.
#pragma once
#include <cmath>
#include <cstdio>
#include <functional>
#include <string>
#include <vector>
#include "core/engine.h"

struct TestCase { const char* name; void (*fn)(); };
std::vector<TestCase>& allTests();
struct TestReg { TestReg(const char* n, void (*f)()) { allTests().push_back({n, f}); } };
void failTest(const char* file, int line, const std::string& what);
extern std::atomic<long> gAudioAllocs;          // allocations made on audio threads

#define TEST(name) static void test_##name(); static TestReg reg_##name(#name, test_##name); static void test_##name()
#define CHECK(c) do { if (!(c)) failTest(__FILE__, __LINE__, #c); } while (0)
#define NEAR(a, b, tol) do { double a_ = (a), b_ = (b); if (!(std::fabs(a_ - b_) <= (tol))) failTest(__FILE__, __LINE__, std::string(#a " = ") + std::to_string(a_) + ", wanted " + std::to_string(b_) + " +- " + std::to_string((double)(tol))); } while (0)

namespace mqt {
using namespace mq;

struct Stereo { std::vector<float> l, r; };

// An engine on a virtual device: run() is the sound card.
struct Rig {
    std::vector<json> events;
    std::mutex m;
    Engine e;
    double sr;
    explicit Rig(int rate = 48000, int workers = 0);
    json call(const std::string& method, json p = json::object()) { return e.call(method, p); }
    std::string code(const std::string& method, json p = json::object());   // error code, "" when it worked
    // Renders n frames in blocks of the given sizes, in turn.
    Stereo run(int64_t n, std::vector<int> blocks = {480});
    void play(double from = 0) { call("transport.play", {{"from", from}, {"force", true}}); }
    json waitEvent(const std::string& name, double seconds = 60);
    json render(json p);                    // render.start and wait; returns render.done
};
json midiTrack(const std::string& id, json notes, double len = 1000);
json note(double p, double len, double key, double cents = 0, double vel = 1);
std::string tempFile(const std::string& name);
void writeWav(const std::string& path, const std::vector<float>& mono, int rate);
double rms(const std::vector<float>& x, size_t a, size_t b);
double maxDiff(const std::vector<float>& a, const std::vector<float>& b, size_t from = 0);
// Frequency of the strongest partial near hz, by a fine search on a windowed
// Fourier sum; good to a few hundredths of a cent on a steady tone.
double measureHz(const std::vector<float>& x, size_t a, size_t b, double rate, double hz);
inline double centsBetween(double a, double b) { return 1200 * std::log2(a / b); }
}  // namespace mqt
