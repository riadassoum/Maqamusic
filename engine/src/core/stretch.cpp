#include "stretch.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <complex>
#include <random>
#include "dsp/fft.h"
#include "util.h"

namespace mq {
namespace {
using C = std::complex<float>;

// The source, read forwards through a window that slides over it.
class Reader {
public:
    Reader(Decoder& d, int keep) : d_(d), keep_(keep) { tmp_.resize((size_t)(kRead * d.channels)); }
    int channels() const { return std::min(2, d_.channels); }
    // Samples [a, a + n); silence outside the file. Calls must not go back by
    // more than `keep` samples.
    void get(int64_t a, int n, float* l, float* r) {
        while (have_ < a + n && !end_) {
            int64_t got = d_.read(tmp_.data(), kRead);
            if (got <= 0) { end_ = true; break; }
            for (int64_t i = 0; i < got; ++i) { b_[0].push_back(tmp_[(size_t)(i * d_.channels)]); b_[1].push_back(tmp_[(size_t)(i * d_.channels + (d_.channels > 1))]); }
            have_ += got;
        }
        int64_t drop = a - keep_ - from_;
        if (drop > (1 << 17)) { drop = std::min<int64_t>(drop, (int64_t)b_[0].size()); for (auto& b : b_) b.erase(b.begin(), b.begin() + (long)drop); from_ += drop; }
        for (int i = 0; i < n; ++i) {
            int64_t q = a + i - from_;
            bool in = q >= 0 && q < (int64_t)b_[0].size();
            l[i] = in ? b_[0][(size_t)q] : 0;
            r[i] = in ? b_[1][(size_t)q] : 0;
        }
    }
private:
    static constexpr int kRead = 16384;
    Decoder& d_;
    int keep_;
    std::vector<float> tmp_, b_[2];
    int64_t from_ = 0, have_ = 0;
    bool end_ = false;
};

// Where something is struck: the energy of the upper half of the sound leaps.
std::vector<int64_t> findAttacks(Decoder& d, const std::atomic<bool>& cancel) {
    std::vector<int64_t> v;
    const int h = std::max(16, (int)(d.rate * 0.0027));
    std::vector<float> x((size_t)(h * d.channels));
    double slow = 0, last = 0, before = 0;
    int64_t at = 0, quiet = -(1 << 30);
    for (int64_t n; !cancel && (n = d.read(x.data(), h)) > 0; at += n) {
        double e = 0;
        for (int64_t i = 0; i < n; ++i) {
            double s = x[(size_t)(i * d.channels)] + (d.channels > 1 ? x[(size_t)(i * d.channels + 1)] : 0);
            double df = s - last;
            last = s;
            e += df * df;
        }
        e /= (double)n;
        if (e > 1e-7 && e > 8 * slow && e > 3 * before && at - quiet > (int64_t)(d.rate * 0.05)) { v.push_back(std::max<int64_t>(0, at - h)); quiet = at; }   // it may have begun late in the block before
        before = e;
        slow += (e - slow) * (e > slow ? 0.3 : 0.12);
    }
    return v;
}
}  // namespace

// Phase vocoder with the phases of a peak's surroundings locked to the peak
// (Laroche and Dolson, 1999). Two frames are analysed for every one written,
// one output hop apart in the source, so the turn of each phase is measured
// and not estimated: the pitch cannot drift. One rotation serves both
// channels, which keeps the stereo picture. A struck sound is taken whole from
// the one frame that begins on it, so it stays sharp and sounds only once.
bool stretchFile(const std::string& in, const std::string& out, double factor, const std::atomic<bool>& cancel, std::string& err) {
    auto d = Decoder::open(in, err);
    if (!d) return false;
    std::vector<int64_t> hits = findAttacks(*d, cancel);
    if (cancel) return false;
    d = Decoder::open(in, err);
    if (!d) return false;
    const int N = d->rate > 70000 ? 8192 : d->rate > 30000 ? 4096 : 2048, hop = N / 8, H = N / 2;
    Reader rd(*d, 2 * N);
    int ch = rd.channels();
    auto w = AudioWriter::create(out, FileFormat::Wav32f, (int)std::lround(d->rate), ch, false, err);
    if (!w) return false;
    Fft fft;
    fft.prepare(N);
    std::vector<float> win((size_t)N), l((size_t)N), r((size_t)N), ov[2], norm((size_t)N, 0.0f), block((size_t)(hop * ch));
    for (auto& o : ov) o.assign((size_t)N, 0.0f);
    for (int i = 0; i < N; ++i) win[(size_t)i] = (float)(0.5 - 0.5 * std::cos(2 * kPi * i / N));
    std::vector<C> x((size_t)N), y((size_t)N), last((size_t)N), rot((size_t)H + 1, C(1, 0)), nrot((size_t)H + 1), pr((size_t)N);
    std::vector<float> mag((size_t)H + 1), mask((size_t)N);
    const int soft = std::max(8, (int)(d->rate * 0.001)), body = (int)(d->rate * 0.012);
    const int64_t total = (int64_t)std::llround((double)d->frames * factor);
    int64_t segment = -1;
    // Left and right as the two halves of one complex transform.
    auto spectrum = [&](int64_t at, std::vector<C>& z, bool masked) {
        rd.get(at - H, N, l.data(), r.data());
        for (int i = 0; i < N; ++i) { float g = win[(size_t)i] * (masked ? mask[(size_t)i] : 1); z[(size_t)i] = C(l[(size_t)i] * g, r[(size_t)i] * g); }
        fft.run(z.data(), false);
    };
    // Sum over both channels of a * conj(b) in bin k.
    auto cross = [&](const std::vector<C>& a, const std::vector<C>& b, int k) {
        size_t i = (size_t)k, j = (size_t)((N - k) & (N - 1));
        C al = (a[i] + std::conj(a[j])) * 0.5f, ar = (a[i] - std::conj(a[j])) * C(0, -0.5f);
        C bl = (b[i] + std::conj(b[j])) * 0.5f, br = (b[i] - std::conj(b[j])) * C(0, -0.5f);
        return al * std::conj(bl) + ar * std::conj(br);
    };
    int64_t written = 0;
    size_t nextHit = 0;
    for (int64_t t = 0; written < total; t += hop) {          // t: centre of the frame in the output
        if (cancel) return false;
        int64_t a = (int64_t)std::llround((double)t / factor);
        while (nextHit < hits.size() && hits[nextHit] <= a) ++nextHit;
        int64_t begin = nextHit ? hits[nextHit - 1] : INT64_MIN / 4, end = nextHit < hits.size() ? hits[nextHit] : INT64_MAX / 4;
        bool fresh = (int64_t)nextHit != segment;
        segment = (int64_t)nextHit;
        // The attack lands exactly where it belongs, between the hops too.
        if (fresh && nextHit && factor != 1) a = begin + (t - (int64_t)std::llround((double)begin * factor));
        // This frame speaks for the stretch between two attacks only.
        int64_t from = fresh ? begin : begin + (factor == 1 ? 0 : body);
        bool cut = from > a - H || end < a + H;
        if (cut)
            for (int i = 0; i < N; ++i) {
                double p = (double)(a - H + i);
                mask[(size_t)i] = (float)(clamp((p - (double)from) / soft + 1, 0.0, 1.0) * clamp(((double)end - p) / soft - 1, 0.0, 1.0));
            }
        spectrum(a, x, cut);
        if (fresh) std::fill(rot.begin(), rot.end(), C(1, 0));
        else {
            spectrum(a - hop, pr, cut);
            for (int k = 0; k <= H; ++k) mag[(size_t)k] = std::norm(x[(size_t)k]) + std::norm(x[(size_t)((N - k) & (N - 1))]);
            // Each bin follows the peak it belongs to; regions meet in the valleys.
            int start = 0, peak = -1;
            auto turn = [&](int p, int s, int e) {
                C z = p >= 0 ? rot[(size_t)p] * cross(last, pr, p) : C(1, 0);
                float m = std::abs(z);
                z = m > 1e-20f ? z / m : C(1, 0);
                for (int k = s; k <= e; ++k) nrot[(size_t)k] = z;
            };
            for (int k = 0; k <= H; ++k) {
                auto at = [&](int j) { return j < 0 || j > H ? -1.0f : mag[(size_t)j]; };
                if (!(at(k) > at(k - 1) && at(k) >= at(k + 1) && at(k) > at(k - 2) && at(k) >= at(k + 2))) continue;
                if (peak >= 0) {
                    int v = peak;
                    for (int j = peak; j <= k; ++j) if (mag[(size_t)j] < mag[(size_t)v]) v = j;
                    turn(peak, start, v);
                    start = v + 1;
                }
                peak = k;
            }
            turn(peak, start, H);
            rot.swap(nrot);
        }
        last = x;
        for (int k = 0; k <= H; ++k) {
            y[(size_t)k] = x[(size_t)k] * rot[(size_t)k];
            if (k > 0 && k < H) y[(size_t)(N - k)] = x[(size_t)(N - k)] * std::conj(rot[(size_t)k]);
        }
        fft.run(y.data(), true);
        for (int i = 0; i < N; ++i) {
            float g = win[(size_t)i], m = cut ? mask[(size_t)i] : 1;
            ov[0][(size_t)i] += y[(size_t)i].real() / (float)N * g * m;
            ov[1][(size_t)i] += y[(size_t)i].imag() / (float)N * g * m;
            norm[(size_t)i] += g * g * m * m;
        }
        // The first hop of the window is final now; it lies at t - H.
        int64_t at = t - H;
        for (int i = 0; i < hop; ++i)
            for (int c = 0; c < ch; ++c) block[(size_t)(i * ch + c)] = ov[c][(size_t)i] / std::max(norm[(size_t)i], 0.02f);
        int skip = (int)clamp<int64_t>(-at, 0, hop), n = (int)clamp<int64_t>(total - std::max<int64_t>(at, 0), 0, hop - skip);
        if (n > 0) {
            if (!w->write(block.data() + skip * ch, n)) { err = "The stretched sound could not be written; the disk may be full."; return false; }
            written += n;
        }
        for (auto* v : {&ov[0], &ov[1], &norm}) { std::copy(v->begin() + hop, v->end(), v->begin()); std::fill(v->end() - hop, v->end(), 0.0f); }
    }
    if (!w->close()) { err = "The stretched sound could not be written; the disk may be full."; return false; }
    return true;
}

Stretcher::~Stretcher() {
    { std::lock_guard<std::mutex> g(m_); quit_ = true; if (now_) now_->cancel = true; }
    cv_.notify_all();
    if (th_.joinable()) th_.join();
}
std::shared_ptr<Stretcher::Item> Stretcher::get(const std::string& file, double factor) {
    char f[32];
    snprintf(f, sizeof f, "%.9g", factor);
    std::string key = file + "|" + std::to_string(fileSizeUtf8(file)) + "|" + f;
    std::lock_guard<std::mutex> g(m_);
    if (auto i = items_[key].lock()) return i;
    for (auto it = items_.begin(); it != items_.end();) { if (it->second.expired() && it->first != key) it = items_.erase(it); else ++it; }
    if (!count_) count_ = (int)(std::random_device{}() & 0xffffff) << 6;
    auto i = std::make_shared<Item>();
    i->key = key; i->in = file; i->factor = factor;
    i->file = tempDirUtf8() + "maqamusic-stretch-" + std::to_string(++count_) + ".wav";
    items_[key] = i;
    todo_.push_back(i);
    if (!th_.joinable()) th_ = std::thread([this] { run(); });
    cv_.notify_all();
    return i;
}
void Stretcher::wait(const Item& i) {
    std::unique_lock<std::mutex> g(m_);
    ready_.wait(g, [&] { return i.state != Working || quit_; });
}
void Stretcher::run() {
    std::unique_lock<std::mutex> g(m_);
    for (;;) {
        cv_.wait(g, [&] { return quit_ || !todo_.empty(); });
        if (quit_) return;
        now_ = todo_.front().lock();
        todo_.pop_front();
        if (!now_) continue;
        auto item = now_;
        g.unlock();
        std::string err;
        bool ok = stretchFile(item->in, item->file, item->factor, item->cancel, err);
        item->err = err;
        g.lock();
        item->state = ok ? Ready : Failed;
        now_.reset();
        done_ = true;
        ready_.notify_all();
        g.unlock();
        item.reset();                      // may delete the file, if nobody wants it now
        g.lock();
    }
}

}  // namespace mq
