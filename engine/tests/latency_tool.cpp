// Tests of the way from a key to the sound card, and a small program for the
// Python tests:
//   latencytool test             runs the tests below
//   latencytool board RATE BLOCK reads live.board commands as JSON lines and
//                                writes what they sound like, 32-bit stereo;
//                                {"run":N} renders N frames
#include <chrono>
#include <cstdio>
#include <cstring>
#include <iostream>
#include <random>
#include <thread>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include "core/graph.h"
#include "core/util.h"
#include "dsp/liveboard.h"
#include "io/latency.h"
#include "json.hpp"

using namespace mq;
using json = nlohmann::json;

static int gFails = 0;
#define CHECK(c) do { if (!(c)) { printf("  FAILED line %d: %s\n", __LINE__, #c); ++gFails; } } while (0)

// A sound card in numbers: takes one period at each tick from what is queued,
// plays silence for what is missing. The program wakes a little after the tick.
struct Card {
    double rate, ppm;
    int period;
    int64_t queued = 0, taken = 0;
    int gaps = 0;
    // Returns the time of the tick and does its work.
    double tick(int64_t k) {
        if (queued >= period) { queued -= period; taken += period; }
        else { taken += queued; queued = 0; ++gaps; }
        return (double)k * period / (rate * (1 + ppm * 1e-6));
    }
};
struct Outcome { int gaps; int64_t counted; int queue, grown; };
static Outcome play(int period, int queue, double seconds, double wakeMs, double stallEvery, double stallMs, bool adaptive, double ppm = 150, unsigned seed = 1) {
    const double rate = 48000;
    std::mt19937 rng(seed);
    std::exponential_distribution<double> late(1 / (wakeMs * 1e-3));
    Card c{rate, ppm, period};
    GlitchMeter m;
    QueueTuner t;
    m.start(rate, period);
    t.start((int)rate, period, queue, adaptive);
    c.queued = queue;
    int64_t written = queue;
    double busyUntil = 0, nextStall = stallEvery > 0 ? 2 : 1e9;
    int grown = 0;
    for (int64_t k = 1; k * period < (int64_t)(seconds * rate); ++k) {
        double now = c.tick(k);
        if (now >= nextStall) { busyUntil = now + stallMs * 1e-3; nextStall += stallEvery; }
        if (now < busyUntil) continue;                   // not scheduled at all: the wake-ups merge
        double w = now + std::min(late(rng), 0.9 * period / rate);
        if (m.add(w, written - c.queued, c.queued) && t.glitch(w)) ++grown;
        int n = t.queue() - (int)c.queued;
        if (n > 0) { c.queued += n; written += n; }
    }
    return {c.gaps, m.count(), t.queue(), grown};
}

static void testMeter() {
    // Late but in time: never a gap, whatever the drift between the clocks.
    for (int period : {128, 144, 256, 441, 480}) for (double ppm : {-300.0, 0.0, 300.0}) {
        Outcome o = play(period, period * 2, 120, 0.4, 0, 0, false, ppm);
        CHECK(o.gaps == 0 && o.counted == 0);
    }
    // One stall of a few periods is one gap heard, and counted once.
    for (int period : {128, 256, 480}) {
        Outcome o = play(period, period * 2, 61, 0.2, 5, 1000.0 * period * 5 / 48000, false);
        CHECK(o.gaps > 0);
        CHECK(o.counted >= 11 && o.counted <= 12);
    }
}
static void testJumpyDriver() {
    // A driver that hands back frames in uneven lumps, but is never empty.
    std::mt19937 rng(3);
    GlitchMeter m;
    m.start(48000, 480);
    int64_t taken = 0;
    for (int k = 1; k < 6000; ++k) {
        if (rng() % 10 < 7) taken = k * 480 - (int64_t)(rng() % 3) * 480;
        m.add(k * 0.01, taken, 480);
    }
    CHECK(m.count() == 0);
}
static void testTuner() {
    // Stalls of 12 ms every second: 5 ms queued crackle, and the queue grows
    // until they no longer do, but not without end.
    Outcome o = play(128, 256, 120, 0.2, 1, 12, true);
    CHECK(o.grown >= 2);
    CHECK(o.queue >= 48 * 12 && o.queue <= 48 * 25);
    Outcome late = play(128, o.queue, 60, 0.2, 1, 12, true);
    CHECK(late.grown == 0);
    // One stall a minute is not worth a longer delay.
    Outcome rare = play(128, 256, 180, 0.2, 60, 12, true);
    CHECK(rare.grown == 0 && rare.queue == 256);
    // The user's fixed choice stays.
    Outcome fixed = play(128, 256, 30, 0.2, 1, 12, false);
    CHECK(fixed.queue == 256);
    QueueTuner t;
    t.start(48000, 480, 480, true);
    for (int i = 0; i < 100; ++i) t.glitch(i * 0.5);
    CHECK(t.queue() == t.limit() && t.limit() == 4800);
    CHECK(QueueTuner::beginWith(48000, 128, 5) == 256 && QueueTuner::beginWith(48000, 480, 5) == 480 && QueueTuner::beginWith(48000, 128, 0) == 128 && QueueTuner::beginWith(44100, 441, 30) == 1323);
}

static std::vector<float> board(LiveBoard& b, int rate, int block, int n) {
    std::vector<float> l((size_t)n, 0.0f), r((size_t)n, 0.0f);
    for (int i = 0; i < n; i += block) b.mix(&l[(size_t)i], &r[(size_t)i], std::min(block, n - i));
    return l;
}
// Phase advance per second between two places of a steady tone.
static double hzOf(const std::vector<float>& x, double rate, double guess) {
    auto phase = [&](size_t a, size_t n) {
        double c = 0, s = 0;
        for (size_t i = 0; i < n; ++i) { double w = 0.5 - 0.5 * std::cos(2 * kPi * (double)i / (double)n), p = 2 * kPi * guess * (double)(a + i) / rate; c += w * x[a + i] * std::cos(p); s -= w * x[a + i] * std::sin(p); }
        return std::atan2(s, c);
    };
    size_t n = (size_t)(rate / 4), gap = (size_t)(rate / 2);
    double d = phase(gap, n) - phase(gap / 2, n);
    d -= 2 * kPi * std::nearbyint(d / (2 * kPi));
    return guess + d / (2 * kPi) * rate / (double)(gap - gap / 2);
}
static void testBoard() {
    for (int rate : {44100, 48000, 96000, 192000, 22050}) for (int block : {128, 480}) {
        LiveBoard b;
        b.prepare(rate);
        b.command({{"o", "bus"}, {"b", 1}, {"kind", 0}}, nowNs());
        b.command({{"o", "set"}, {"b", 1}, {"wide", 0}, {"master", 1}}, nowNs());
        const double hz = 440 * std::exp2(50.0 / 1200);
        b.command({{"o", "m"}, {"b", 1}, {"v", 7}, {"a", {hz, 1, 1, 0, 0.5, 1, 0.006, 0, 2.5, 0, 0, 0, 0, 0}}, {"pt", {1}}}, nowNs());
        auto x = board(b, rate, block, rate);
        CHECK(std::fabs(1200 * std::log2(hzOf(x, rate, hz) / hz)) < 0.05);
        // The note is there at once: within the converter's half millisecond
        // and the instrument's own 6 ms attack.
        size_t first = 0;
        while (first < x.size() && std::fabs(x[first]) < 1e-4) ++first;
        CHECK((double)first / rate < 0.0022);
        b.command({{"o", "r"}, {"b", 1}, {"v", 7}}, nowNs());
        x = board(b, rate, block, rate / 5);
        CHECK(std::fabs(x.back()) < 1e-6);
    }
}
static void testOrders() {
    // Whatever arrives, nothing breaks: wrong types, unknown numbers, late orders.
    LiveBoard b;
    auto refuses = [&](json p) { try { b.command(p, nowNs()); } catch (const std::exception&) { return true; } return false; };
    CHECK(refuses({{"o", "m"}, {"b", 1}}));
    CHECK(refuses({{"o", "nonsense"}}));
    CHECK(refuses(json::array()));
    CHECK(refuses({{"o", "bank"}, {"k", 1}, {"path", "/nowhere"}, {"n", 100}}));
    b.command({{"o", "bus"}, {"b", 1}, {"kind", 1}}, nowNs());
    CHECK(refuses({{"o", "s"}, {"b", 1}, {"k", 5}, {"vs", {{0, 1, 2}}}}));
    b.command({{"o", "bus"}, {"b", 2}, {"kind", 0}}, nowNs());
    b.command({{"o", "m"}, {"b", 2}, {"v", "x"}, {"a", {"a", nullptr, 3}}, {"pt", {"q"}}}, nowNs());
    b.command({{"o", "r"}, {"b", 2}, {"v", 99}}, nowNs());
    b.command({{"o", "rack"}, {"b", 2}, {"rack", {{"eq", {{"on", 1}, {"s", {1, 2}}}}, {"delay", {{"on", 1}, {"time", 1e9}}}}}}, nowNs());
    auto x = board(b, 48000, 128, 9600);
    for (float v : x) if (!std::isfinite(v)) { CHECK(false); break; }
    b.command({{"o", "bye"}, {"b", 2}}, nowNs());
    CHECK(refuses({{"o", "r"}, {"b", 2}, {"v", 1}}));
    board(b, 48000, 128, 480);
    // Flooding it loses notes, never memory or the program.
    for (int i = 0; i < 5000; ++i) b.command({{"o", "y"}, {"b", 1}, {"v", i}, {"a", {0.99, 0.5, 0.5, 5}}, {"pt", {{0.1, 1}}}}, nowNs());
    board(b, 48000, 128, 48000);
    CHECK(b.status()["dropped"].get<int>() > 0);
    CHECK(b.status()["voices"].get<int>() == 0);
}

int main(int argc, char** argv) {
    if (argc >= 4 && !strcmp(argv[1], "board")) {
#ifdef _WIN32
        _setmode(_fileno(stdout), _O_BINARY);
#endif
        int rate = atoi(argv[2]), block = std::max(1, atoi(argv[3]));
        LiveBoard b;
        b.prepare(rate);
        std::string line;
        while (std::getline(std::cin, line)) {
            json p = json::parse(line);
            if (p.contains("run")) {
                int n = p["run"];
                std::vector<float> l((size_t)block), r((size_t)block), o((size_t)block * 2);
                for (int done = 0; done < n;) {
                    int m = std::min(block, n - done);
                    std::fill(l.begin(), l.end(), 0.0f);
                    std::fill(r.begin(), r.end(), 0.0f);
                    b.mix(l.data(), r.data(), m);
                    for (int i = 0; i < m; ++i) { o[(size_t)(2 * i)] = l[(size_t)i]; o[(size_t)(2 * i + 1)] = r[(size_t)i]; }
                    fwrite(o.data(), 8, (size_t)m, stdout);
                    done += m;
                }
            } else {
                try { b.command(p, nowNs()); } catch (const std::exception& e) { fprintf(stderr, "%s\n", e.what()); return 3; }
            }
        }
        return 0;
    }
    struct { const char* name; void (*f)(); } all[] = {{"gaps are counted, late wake-ups are not", testMeter}, {"a driver that reports in jumps is no gap", testJumpyDriver}, {"the queue grows as far as needed", testTuner}, {"pitch and start of a live note", testBoard}, {"bad orders are refused", testOrders}};
    for (auto& t : all) { int before = gFails; t.f(); printf("%s %s\n", gFails == before ? "ok" : "FAILED", t.name); }
    return gFails ? 1 : 0;
}
