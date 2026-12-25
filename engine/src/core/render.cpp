#include "render.h"

namespace mq {

RenderJob::RenderJob(Setup s) : s_(std::move(s)), proc_(std::make_unique<Processor>(s_.workers)) {
    beat_ = nowNs();
    proc_->setOffline(true);
    proc_->loudness.prepare(s_.snap->sampleRate);
    proc_->publish(s_.snap);
    th_ = std::thread([this] { run(); });
}
RenderJob::~RenderJob() {
    cancel_ = true;
    if (th_.joinable()) th_.join();
}

void RenderJob::run() {
    constexpr int kN = 512;
    const Snapshot& sn = *s_.snap;
    const double sr = sn.sampleRate;
    int64_t t0 = nowNs();
    struct Sink { std::unique_ptr<AudioWriter> w; std::string part, path; int64_t skip = 0; const float *l = nullptr, *r = nullptr; };
    std::vector<Sink> sinks(s_.outs.size());
    auto fail = [&](const std::string& e, bool cancelled) {
        for (auto& k : sinks) { k.w.reset(); if (!k.part.empty()) removeUtf8(k.part); }
        r_.ok = false; r_.cancelled = cancelled; r_.error = e;
        done_ = true;
    };
    // With normalising, the gain is only known afterwards: a float file first.
    bool two = s_.norm != Setup::None;
    std::vector<float> ml(kN), mr(kN), il((size_t)kN * 2);
    std::string err;
    for (size_t i = 0; i < sinks.size(); ++i) {
        Sink& k = sinks[i];
        k.path = s_.outs[i].file;
        k.part = k.path + ".part";
        k.w = AudioWriter::create(k.part, two ? FileFormat::Wav32f : s_.format, (int)sr, 2, s_.dither, err);
        if (!k.w) return fail(err, false);
        const SnapNode& nd = s_.outs[i].node < 0 ? sn.nodes.back() : sn.nodes[(size_t)s_.outs[i].node];
        k.skip = nd.latencyOut;
        float* const* b = s_.prefader && s_.outs[i].node >= 0 ? nd.rt->pre : nd.rt->post;
        k.l = b[0]; k.r = b[1];
    }
    LoudnessMeter meter;
    meter.prepare(sr);
    Command c;
    c.type = Command::Play;
    c.pos = c.countInFrom = s_.from;
    c.stopAt = s_.to;
    proc_->send(c);
    int64_t len = s_.to - s_.from, maxSkip = sn.latency;
    int64_t tail = (int64_t)((s_.tail < 0 ? 30.0 : s_.tail) * sr), total = len + tail;
    int64_t quiet = 0, end = total;
    int n = 0;
    for (int64_t pos = 0; pos < end + maxSkip; pos += n) {
        if (cancel_) return fail("The render was cancelled.", true);
        n = (int)std::min<int64_t>(kN, end + maxSkip - pos);
        // The stems are read from the tracks' own buffers, which hold one
        // segment; the transport starts a new one where it stops.
        if (pos < len) n = (int)std::min<int64_t>(n, len - pos);
        proc_->process(nullptr, 0, ml.data(), mr.data(), n);
        float pk = 0;
        for (int i = 0; i < n; ++i) pk = std::max(pk, std::max(std::fabs(ml[(size_t)i]), std::fabs(mr[(size_t)i])));
        for (auto& k : sinks) {
            int a = (int)clamp<int64_t>(k.skip - pos, 0, n), b = (int)clamp<int64_t>(end + k.skip - pos, 0, n);
            if (a >= b) continue;
            for (int i = a; i < b; ++i) {
                il[(size_t)(2 * i)] = k.l[i]; il[(size_t)(2 * i + 1)] = k.r[i];
                if (s_.tail < 0) pk = std::max(pk, std::max(std::fabs(k.l[i]), std::fabs(k.r[i])));
            }
            if (!k.w->write(&il[(size_t)(2 * a)], b - a)) return fail("The file could not be written. The disk may be full: " + k.path, false);
        }
        int a = (int)clamp<int64_t>(maxSkip - pos, 0, n), b = (int)clamp<int64_t>(end + maxSkip - pos, 0, n);
        if (a < b) meter.process(&ml[(size_t)a], &mr[(size_t)a], b - a);
        if (s_.tail < 0 && pos > len + maxSkip) {
            // Half a second below -90 dB: the reverb is over.
            quiet = pk < 3e-5f ? quiet + n : 0;
            if (quiet > sr / 2) end = std::min(end, std::max<int64_t>(len, pos + n - maxSkip));
        }
        progress_ = (two ? 0.9 : 1.0) * std::min(1.0, (double)pos / (double)std::max<int64_t>(1, len));
        beat_ = nowNs();
    }
    // Push the last samples through the oversampling filter of the peak meter.
    std::vector<float> zero(TruePeak::kTaps);
    double lufs = meter.integrated();
    meter.process(zero.data(), zero.data(), TruePeak::kTaps);
    r_.lufs = lufs;
    r_.truePeak = meter.truePeakDb();
    for (auto& k : sinks) if (!k.w->close()) return fail("The file could not be written. The disk may be full: " + k.path, false);
    if (two) {
        double g = 0;
        if (r_.truePeak > -140) {
            g = s_.norm == Setup::Peak ? s_.ceiling - r_.truePeak : (r_.lufs > -70 ? s_.target - r_.lufs : 0);
            // Loudness is never bought with clipping; the result says so.
            if (r_.truePeak + g > s_.ceiling) { r_.limited = s_.norm == Setup::Lufs; g = s_.ceiling - r_.truePeak; }
        }
        float lin = (float)std::pow(10.0, g / 20);
        r_.gain = g;
        if (r_.lufs > -150) r_.lufs += g;
        if (r_.truePeak > -150) r_.truePeak += g;
        for (auto& k : sinks) {
            auto d = Decoder::open(k.part, err);
            std::string p2 = k.path + ".part2";
            auto w = AudioWriter::create(p2, s_.format, (int)sr, 2, s_.dither, err);
            bool good = d && w;
            while (good && !cancel_) {
                int64_t n = d->read(il.data(), kN);
                if (n <= 0) break;
                for (int64_t i = 0; i < 2 * n; ++i) il[(size_t)i] *= lin;
                good = w->write(il.data(), n);
                beat_ = nowNs();
            }
            good = good && w->close();
            d.reset(); w.reset();
            removeUtf8(k.part);
            k.part = p2;
            if (cancel_) return fail("The render was cancelled.", true);
            if (!good) return fail("The file could not be written. The disk may be full: " + k.path, false);
        }
    }
    for (auto& k : sinks) {
        k.w.reset();
        if (!renameUtf8(k.part, k.path)) return fail("The finished file could not be put in place; it may be open in another program: " + k.path, false);
        k.part.clear();
    }
    r_.seconds = (double)end / sr;
    r_.took = (double)(nowNs() - t0) * 1e-9;
    r_.ok = true;
    progress_ = 1;
    done_ = true;
}

}  // namespace mq
