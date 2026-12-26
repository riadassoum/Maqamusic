#include "graph.h"
#include <chrono>
#include <climits>
#include <cstring>
#include <thread>
#include "resample.h"
#ifdef _WIN32
#include <windows.h>
#include <avrt.h>
#else
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#endif

namespace mq {

int64_t nowNs() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

// ---- lanes ----------------------------------------------------------------

float Lane::at(int64_t t) const {
    if (t <= pts.front().frame) return pts.front().v;
    if (t >= pts.back().frame) return pts.back().v;
    auto it = std::upper_bound(pts.begin(), pts.end(), t, [](int64_t f, const Pt& p) { return f < p.frame; });
    const Pt &b = *it, &a = *(it - 1);
    if (a.shape == 0) return a.v;
    double x = (double)(t - a.frame) / (double)(b.frame - a.frame);
    if (a.shape == 2) x = x * x * (3 - 2 * x);
    return a.v + (b.v - a.v) * (float)x;
}

// ---- tracks ---------------------------------------------------------------

TrackRt::TrackRt() {
    constexpr int kBufs = 4 + 2 + 2 + 2 + 2 + 5, kStride = kMaxBlock + 16;
    mem.assign((size_t)kBufs * kStride, 0.0f);
    float* p = mem.data();
    auto take = [&] { float* r = p; p += kStride; return r; };
    for (auto& b : work) b = take();
    for (auto& b : fxOut) b = take();
    for (auto& b : pre) b = take();
    for (auto& b : post) b = take();
    for (auto& b : tmp) b = take();
    for (auto& b : arr) b = take();
    active.reserve(512);
    notes.reserve(4096);
    params.reserve(4096);
    ccs.reserve(2048);
    wheel.reserve(2048);
    liveNotes.reserve(256);
    liveCcs.reserve(256);
}

// ---- worker threads -------------------------------------------------------

namespace {
class Sem {
public:
#ifdef _WIN32
    Sem() { h_ = CreateSemaphoreW(nullptr, 0, 1 << 20, nullptr); }
    ~Sem() { CloseHandle(h_); }
    void post() { ReleaseSemaphore(h_, 1, nullptr); }
    void wait() { WaitForSingleObject(h_, INFINITE); }
private:
    HANDLE h_;
#else
    Sem() { sem_init(&s_, 0, 0); }
    ~Sem() { sem_destroy(&s_); }
    void post() { sem_post(&s_); }
    void wait() { while (sem_wait(&s_) != 0) {} }
private:
    sem_t s_;
#endif
};
inline void relax(int& spins) {
    if (++spins < 2000) {
#if defined(__SSE2__)
        _mm_pause();
#endif
    } else if (spins < 2200) {
        std::this_thread::yield();
    } else {
        // Somebody holding work was put to sleep; give up the processor to it.
        std::this_thread::sleep_for(std::chrono::microseconds(20));
    }
}
}  // namespace

struct Processor::Pool {
    std::vector<std::thread> threads;
    Sem wake;
    std::atomic<bool> quit{false}, open{false};
    std::atomic<int> inside{0};
    std::atomic<uint64_t> ticket{0};      // level << 32 | next node of that level
    std::atomic<int> done{0};
};

Processor::Processor(int workers) {
    hist_.resize(kHist);
    hist_[0] = {0, 0, false, false, false, false, false, 0};
    histCount_ = 1;
    scratch_.resize((size_t)workers + 1);
    for (auto& s : scratch_) { s.l.resize(kMaxBlock * 17 + 1200); s.r.resize(kMaxBlock * 17 + 1200); }
    Sinc::get();
    if (workers > 0) {
        pool_ = std::make_unique<Pool>();
        for (int i = 0; i < workers; ++i) pool_->threads.emplace_back([this, i] { work(i + 1); });
    }
}
Processor::~Processor() {
    if (pool_) {
        pool_->quit = true;
        for (size_t i = 0; i < pool_->threads.size(); ++i) pool_->wake.post();
        for (auto& t : pool_->threads) t.join();
    }
}

void Processor::work(int worker) {
#ifdef _WIN32
    DWORD task = 0;
    struct Back { HANDLE h; ~Back() { if (h) AvRevertMmThreadCharacteristics(h); } } back{AvSetMmThreadCharacteristicsW(L"Pro Audio", &task)};
#else
    sched_param sp{};
    sp.sched_priority = 5;
    pthread_setschedparam(pthread_self(), SCHED_RR, &sp);  // only works with the rights to do so
#endif
    AudioScope scope;
    DenormalGuard dn;
    Pool& p = *pool_;
    for (;;) {
        p.wake.wait();
        if (p.quit) return;
        p.inside.fetch_add(1);
        // Leaves as soon as nothing is left to take: a worker that waited here
        // for the next level could be the one the system puts to sleep.
        while (p.open.load()) {
            uint64_t tk = p.ticket.load(std::memory_order_acquire);
            size_t lvl = (size_t)(tk >> 32);
            int base = snap_->levelStart[lvl], count = snap_->levelStart[lvl + 1] - base, i = (int)(tk & 0xFFFFFFFFu);
            if (i >= count) break;
            if (p.ticket.compare_exchange_strong(tk, tk + 1, std::memory_order_acq_rel)) {
                runNode(base + i, worker);
                p.done.fetch_add(1, std::memory_order_release);
            }
        }
        p.inside.fetch_sub(1);
    }
}

void Processor::runGraph() {
    const Snapshot& s = *snap_;
    size_t levels = s.levelStart.size() - 1;
    // Waking threads costs more than it gains while the project is light.
    bool par = pool_ && (forceWorkers_.load(std::memory_order_relaxed) || load_.load(std::memory_order_relaxed) > 0.25);
    if (par) {
        bool wide = false;
        for (size_t l = 0; l < levels; ++l) wide |= s.levelStart[l + 1] - s.levelStart[l] > 1;
        par = wide;
    }
    if (!par) {
        for (size_t i = 0; i < s.nodes.size(); ++i) runNode((int)i, 0);
        return;
    }
    Pool& p = *pool_;
    p.done.store(0);
    p.ticket.store(0, std::memory_order_release);
    p.open.store(true);
    for (size_t l = 0; l < levels; ++l) {
        int base = s.levelStart[l], count = s.levelStart[l + 1] - base;
        if (l) {
            p.done.store(0, std::memory_order_relaxed);
            p.ticket.store((uint64_t)l << 32, std::memory_order_release);
        }
        for (int i = std::min((int)p.threads.size(), count - 1); i > 0; --i) p.wake.post();
        for (;;) {
            uint64_t tk = p.ticket.load(std::memory_order_acquire);
            int i = (int)(tk & 0xFFFFFFFFu);
            if (i >= count) break;
            if (p.ticket.compare_exchange_strong(tk, tk + 1, std::memory_order_acq_rel)) {
                runNode(base + i, 0);
                p.done.fetch_add(1, std::memory_order_release);
            }
        }
        int spins = 0;
        while (p.done.load(std::memory_order_acquire) < count) relax(spins);
    }
    // Nobody may still look at the snapshot once this returns.
    p.open.store(false);
    int spins = 0;
    while (p.inside.load() > 0) relax(spins);
}

// ---- main-thread side -----------------------------------------------------

void Processor::publish(std::shared_ptr<const Snapshot> s) {
    auto old = cur_;
    cur_ = std::move(s);
    live_.exchange(cur_.get(), std::memory_order_seq_cst);
    if (old) retired_.push_back({std::move(old), epoch()});
    collect();
}
void Processor::collect() {
    uint64_t now = epoch();
    for (size_t i = 0; i < retired_.size();) {
        if (passed(retired_[i].e, now)) { std::swap(retired_[i], retired_.back()); retired_.pop_back(); }
        else ++i;
    }
}
bool Processor::send(const Command& c) {
    while (sendLock_.test_and_set(std::memory_order_acquire)) std::this_thread::yield();
    bool ok = queue_.push(c);
    sendLock_.clear(std::memory_order_release);
    return ok;
}
void Processor::suspend(bool on) {
    suspended_.store(on, std::memory_order_seq_cst);
    if (!on) return;
    uint64_t e = epoch();
    while (!passed(e, epoch())) std::this_thread::sleep_for(std::chrono::microseconds(200));
}
int64_t Processor::heardPosition() const {
    int64_t p = pubPos_.load();
    PlayState st = state();
    if (!cur_ || st == PlayState::Stopped || st == PlayState::Paused) return p;
    double sr = cur_->sampleRate;
    double since = clamp((double)(nowNs() - pubNs_.load()) * 1e-9, 0.0, 0.1);
    int64_t start = pubStart_.load();
    int64_t h = p + (int64_t)(since * sr) - outLatency_.load() - cur_->latency;
    if (cur_->loopOn && pubWrapped_.load() && h < cur_->loopStart) return clamp(h + cur_->loopEnd - cur_->loopStart, cur_->loopStart, cur_->loopEnd);
    if (cur_->loopOn && p < cur_->loopEnd && h >= cur_->loopEnd) h = cur_->loopStart + (h - cur_->loopEnd);
    return std::max(h, std::min(start, p));
}

// ---- transport ------------------------------------------------------------

void Processor::jumpTo(int64_t t, bool moving, bool silent, bool declick, bool retime) {
    Hist h{stream_, t, moving, silent, declick, retime, false, pos_};
    const Hist& last = hist_[(histCount_ - 1) % kHist];
    h.prevMoving = last.moving && !last.silent;
    if (last.stream == stream_) {
        // Several jumps before the next sample are one jump.
        h.prev = last.prev;
        h.prevMoving = last.prevMoving;
        h.retime = retime && last.retime;
        h.declick = declick || last.declick;
        hist_[(histCount_ - 1) % kHist] = h;
    } else {
        hist_[histCount_ % kHist] = h;
        ++histCount_;
    }
    pos_ = t;
}

int Processor::spans(int latency, int n, Span* out) const {
    int64_t s = stream_ - latency, e = s + n;
    size_t i = histCount_ - 1, oldest = histCount_ > (size_t)kHist ? histCount_ - kHist : 0;
    while (i > oldest && hist_[i % kHist].stream > s) --i;
    int k = 0;
    int64_t c = s;
    if (hist_[i % kHist].stream > c) {      // before the first entry: silence
        int64_t m = std::min(e, hist_[i % kHist].stream) - c;
        out[k++] = {0, (int)m, hist_[i % kHist].t, false, false, false, false, false, false, 0};
        c += m;
    }
    for (; c < e && k < kSpanMax; ++i) {
        const Hist& h = hist_[i % kHist];
        int64_t end = i + 1 < histCount_ && k < kSpanMax - 1 ? std::min(e, hist_[(i + 1) % kHist].stream) : e;
        if (end <= c) continue;
        bool j = c == h.stream;
        out[k++] = {(int)(c - s), (int)(end - c), h.moving ? h.t + (c - h.stream) : h.t, h.moving, h.silent, j, j && h.declick, j && h.retime, h.prevMoving, h.prev};
        c = end;
    }
    return k;
}

void Processor::endPass(int64_t early) {
    if (!inPass_) return;
    inPass_ = false;
    RecEvent e{RecEvent::PassEnd};
    e.frame = pos_ - early;
    e.stream = stream_ - early;
    recorded.push(e);
}

void Processor::apply(const Command& c) {
    const Snapshot& s = *snap_;
    auto find = [&]() -> TrackRt* {
        for (auto& n : s.nodes) if (n.rt->uid == c.track) return n.rt.get();
        return nullptr;
    };
    // Where the player heard the music when the key went down.
    auto heard = [&] {
        double late = clamp((double)(cbNs_ - c.arrivalNs) * 1e-9, 0.0, 0.2) * s.sampleRate;
        return pos_ - (int64_t)late - outLatency_.load(std::memory_order_relaxed) - s.latency;
    };
    auto log = [&](RecEvent::Type type, TrackRt* t) {
        if (!t->recordMidi.load(std::memory_order_relaxed) || !record_ || (state_ != PlayState::Recording && state_ != PlayState::CountIn)) return;
        RecEvent e{type, heard(), stream_, c.track, c.voice, c.key, c.cc, c.cents, c.value};
        recorded.push(e);
    };
    switch (c.type) {
    case Command::Play:
        endPass();
        record_ = c.record;
        punchIn_ = c.punchIn;
        punchOut_ = c.punchOut;
        stopAt_ = c.stopAt;
        contentAt_ = c.pos;
        startPos_ = c.pos;
        pubStart_.store(c.countInFrom);
        pubWrapped_.store(false);
        if (c.countInFrom < c.pos) {
            jumpTo(c.countInFrom, true, true, true);
            setState(PlayState::CountIn);
        } else {
            jumpTo(c.pos, true, false, true);
            setState(record_ ? PlayState::Recording : PlayState::Playing);
        }
        break;
    case Command::Stop:
    case Command::Pause: {
        // The player stopped at what was heard, not at what was being computed.
        endPass(outLatency_.load(std::memory_order_relaxed) + s.latency);
        bool was = state_ != PlayState::Stopped && state_ != PlayState::Paused;
        if (was && record_) recorded.push(RecEvent{RecEvent::Stopped, pos_, stream_});
        record_ = false;
        jumpTo(c.pos, false, false, true);
        setState(c.type == Command::Stop ? PlayState::Stopped : PlayState::Paused);
        break;
    }
    case Command::Locate:
        if (state_ == PlayState::Playing) { jumpTo(c.pos, true, false, true); startPos_ = c.pos; pubStart_.store(c.pos); pubWrapped_.store(false); }
        else if (state_ == PlayState::Stopped || state_ == PlayState::Paused) jumpTo(c.pos, false, false, true);
        break;
    case Command::NoteOn:
        if (TrackRt* t = find()) {
            for (size_t i = 0; i < t->active.size(); ++i)
                if (!t->active[i].seq && t->active[i].voice == c.voice) {
                    if (t->liveNotes.size() < t->liveNotes.capacity()) t->liveNotes.push_back({0, NoteEvent::Off, c.voice, t->active[i].key, 0, t->active[i].cents, 0});
                    t->active.erase(t->active.begin() + (long)i);
                    break;
                }
            if (t->active.size() < t->active.capacity() && t->liveNotes.size() < 200) {
                t->active.push_back({c.voice, c.key, false, c.cents, c.value, INT64_MAX, 0});
                t->liveNotes.push_back({0, NoteEvent::On, c.voice, c.key, c.value, c.cents + t->bend, 0});
            }
            log(RecEvent::NoteOn, t);
        }
        break;
    case Command::NoteOff:
        if (TrackRt* t = find()) {
            for (size_t i = 0; i < t->active.size(); ++i)
                if (!t->active[i].seq && t->active[i].voice == c.voice) {
                    // A key tapped within one block still sounds until the block ends.
                    bool on = false;
                    for (auto& e : t->liveNotes) on |= e.type == NoteEvent::On && e.voiceId == c.voice;
                    if (t->liveNotes.size() < t->liveNotes.capacity()) t->liveNotes.push_back({on ? INT_MAX : 0, NoteEvent::Off, c.voice, t->active[i].key, 0, t->active[i].cents, 0});
                    t->active.erase(t->active.begin() + (long)i);
                    break;
                }
            log(RecEvent::NoteOff, t);
        }
        break;
    case Command::Bend:
        if (TrackRt* t = find()) {
            t->bend = c.cents;
            for (auto& a : t->active)
                if (!a.seq && t->liveNotes.size() < 200) t->liveNotes.push_back({0, NoteEvent::Tune, a.voice, a.key, a.vel, a.cents + t->bend, 0});
            if (t->liveCcs.size() < t->liveCcs.capacity()) t->liveCcs.push_back({0, 0, 129, clamp(c.cents / 200.0f, -1.0f, 1.0f)});
            log(RecEvent::Bend, t);
        }
        break;
    case Command::Cc:
        if (TrackRt* t = find()) {
            if (t->liveCcs.size() < t->liveCcs.capacity()) t->liveCcs.push_back({0, 0, c.cc, c.value});
            log(RecEvent::Cc, t);
        }
        break;
    case Command::Panic:
        for (auto& n : s.nodes) {
            TrackRt& t = *n.rt;
            t.liveNotes.clear();
            for (auto& a : t.active)
                if (t.liveNotes.size() < t.liveNotes.capacity()) t.liveNotes.push_back({0, NoteEvent::Choke, a.voice, a.key, 0, a.cents, 0});
            t.active.clear();
            t.bend = 0;
        }
        break;
    case Command::ResetLoudness:
        loudness.reset();
        break;
    }
}

void Processor::process(const float* const* in, int inCh, float* outL, float* outR, int n) {
    AudioScope scope;
    DenormalGuard dn;
    epoch_.fetch_add(1, std::memory_order_seq_cst);
    const Snapshot* s = suspended_.load(std::memory_order_seq_cst) ? nullptr : live_.load(std::memory_order_seq_cst);
    if (!s || s->nodes.empty()) {
        std::fill(outL, outL + n, 0.0f);
        std::fill(outR, outR + n, 0.0f);
        epoch_.fetch_add(1, std::memory_order_seq_cst);
        return;
    }
    cbNs_ = nowNs();
    newSnap_ = s != snap_;
    snap_ = s;
    if (s->tempoGen != tempoGen_) {
        // Stay on the same beat, not on the same sample.
        if (tempoGen_ != 0 && posBeat_ >= 0) {
            int64_t p = s->tempo.beatToFrame(posBeat_, s->sampleRate);
            const Hist& h = hist_[(histCount_ - 1) % kHist];
            if (p != pos_) jumpTo(p, h.moving, h.silent, true, true);
        }
        tempoGen_ = s->tempoGen;
    }
    Command c;
    while (queue_.pop(c)) apply(c);
    if (InputTap* tap = tap_.load(std::memory_order_acquire)) if (in && inCh > 0) tap->push(stream_, in, inCh, n);

    int done = 0;
    const float* inp[16];
    inCh = std::min(inCh, 16);
    while (done < n) {
        int m = std::min(n - done, kMaxBlock);
        bool moving = state_ == PlayState::Playing || state_ == PlayState::Recording || state_ == PlayState::CountIn;
        if (state_ == PlayState::CountIn) {
            if (pos_ >= contentAt_) {
                jumpTo(contentAt_, true, false, true);
                setState(record_ ? PlayState::Recording : PlayState::Playing);
            } else {
                m = (int)std::min<int64_t>(m, contentAt_ - pos_);
            }
        }
        bool loop = moving && state_ != PlayState::CountIn && s->loopOn && pos_ < s->loopEnd;
        if (loop) m = (int)std::min<int64_t>(m, s->loopEnd - pos_);
        // Never "limit - pos_" for a limit that may be endless: in the count-in
        // to the first bar pos_ is negative, and the difference overflows.
        auto upTo = [&](int64_t limit) { if (limit > pos_ && limit < pos_ + m) m = (int)(limit - pos_); };
        if (moving) upTo(stopAt_);
        if (moving && record_ && state_ == PlayState::Recording) {
            if (inPass_ && pos_ >= punchOut_) endPass();
            if (!inPass_ && pos_ >= punchIn_ && pos_ < punchOut_) {
                inPass_ = true;
                RecEvent e{RecEvent::PassStart, pos_, stream_};
                recorded.push(e);
            }
            upTo(inPass_ ? punchOut_ : punchIn_);
        }
        for (int k = 0; k < inCh; ++k) inp[k] = in[k] + done;
        segment(inp, in ? inCh : 0, outL + done, outR + done, m);
        newSnap_ = false;
        stream_ += m;
        if (moving) pos_ += m;
        done += m;
        if (moving && pos_ >= stopAt_) {
            endPass();
            if (record_) recorded.push(RecEvent{RecEvent::Stopped, pos_, stream_});
            record_ = false;
            jumpTo(offline_ ? pos_ : startPos_, false, false, true);
            setState(PlayState::Stopped);
            stopAt_ = INT64_MAX;
        } else if (loop && pos_ >= s->loopEnd) {
            endPass();
            jumpTo(s->loopStart, true, false, false);
            pubWrapped_.store(true, std::memory_order_relaxed);
        }
    }
    posBeat_ = s->tempo.frameToBeat(pos_, s->sampleRate);
    pubPos_.store(pos_);
    pubStream_.store(stream_);
    int64_t t1 = nowNs();
    pubNs_.store(cbNs_);
    double use = (double)(t1 - cbNs_) * 1e-9 / ((double)n / s->sampleRate), l = load_.load(std::memory_order_relaxed);
    load_.store(l + (use - l) * (use > l ? 0.3 : 0.02), std::memory_order_relaxed);
    epoch_.fetch_add(1, std::memory_order_seq_cst);
}

void Processor::segment(const float* const* in, int inCh, float* outL, float* outR, int n) {
    segN_ = n;
    segIn_ = in;
    segInCh_ = inCh;
    runGraph();
    TrackRt& m = *snap_->nodes.back().rt;
    memcpy(outL, m.post[0], (size_t)n * sizeof(float));
    memcpy(outR, m.post[1], (size_t)n * sizeof(float));
    loudness.process(outL, outR, n);
    if (!offline_) click(outL, outR, n);
}

// ---- one track ------------------------------------------------------------

void Processor::runNode(int idx, int worker) {
    const SnapNode& nd = snap_->nodes[(size_t)idx];
    TrackRt& t = *nd.rt;
    const int n = segN_;
    Span sp[kSpanMax];
    int ns = spans(nd.latencyIn, n, sp);
    for (auto* b : t.work) memset(b, 0, (size_t)n * sizeof(float));
    sumInputs(nd, t, sp, ns);
    renderClips(nd, t, sp, ns, worker);
    int ic = t.inputChannel.load(std::memory_order_relaxed);
    if (ic >= 0 && segInCh_ > 0 && t.monitor.load(std::memory_order_relaxed)) {
        int a = ic == 0 ? 0 : std::min(ic - 1, segInCh_ - 1), b = ic == 0 ? std::min(1, segInCh_ - 1) : a;
        for (int i = 0; i < n; ++i) { t.work[0][i] += segIn_[a][i]; t.work[1][i] += segIn_[b][i]; }
    }
    gatherNotes(nd, t, sp, ns);
    runFx(nd, t, sp);
    for (int c = 0; c < 2; ++c) memcpy(t.pre[c], t.work[c], (size_t)n * sizeof(float));
    fader(nd, t);
    t.fresh = false;

    float pl = 0, pr = 0;
    double sl = 0, sr = 0;
    for (int i = 0; i < n; ++i) {
        float a = std::fabs(t.post[0][i]), b = std::fabs(t.post[1][i]);
        pl = std::max(pl, a); pr = std::max(pr, b);
        sl += (double)a * a; sr += (double)b * b;
    }
    // Only this thread raises the peak and only the reader clears it, so a
    // lost race costs one stale peak, never a missed clip.
    if (pl > t.peakL.load(std::memory_order_relaxed)) t.peakL.store(pl, std::memory_order_relaxed);
    if (pr > t.peakR.load(std::memory_order_relaxed)) t.peakR.store(pr, std::memory_order_relaxed);
    if (pl > 1.0f || pr > 1.0f) t.clip.store(true, std::memory_order_relaxed);
    double k = 1 - std::exp(-(double)n / (0.3 * snap_->sampleRate));
    t.msL += (sl / n - t.msL) * k;
    t.msR += (sr / n - t.msR) * k;
    t.rmsL.store((float)std::sqrt(t.msL), std::memory_order_relaxed);
    t.rmsR.store((float)std::sqrt(t.msR), std::memory_order_relaxed);
}

void Processor::sumInputs(const SnapNode& nd, TrackRt& t, const Span* sp, int ns) {
    const int n = segN_;
    for (const SnapEdge& e : nd.in) {
        const SnapNode& from = snap_->nodes[(size_t)e.src];
        SendRt& r = *e.rt;
        float* const* src = e.pre ? from.rt->pre : from.rt->post;
        const float *a = src[0], *b = src[1];
        r.delay.process(a, b, t.tmp[0], t.tmp[1], n, e.delay);
        float *dl = t.work[e.sidechain ? 2 : 0], *dr = t.work[e.sidechain ? 3 : 1];
        if (e.lane >= 0) {
            fillLane((*from.lanes)[(size_t)e.lane], sp, ns, Curve::Cube, t.arr[0], r.lastLane, r.fresh);
            r.gain.snap(r.lastLane);
            for (int i = 0; i < n; ++i) { dl[i] += t.tmp[0][i] * t.arr[0][i]; dr[i] += t.tmp[1][i] * t.arr[0][i]; }
        } else {
            if (r.fresh) { r.gain.setTime(snap_->sampleRate, 10); r.gain.snap(r.level.load(std::memory_order_relaxed)); }
            r.gain.set(r.level.load(std::memory_order_relaxed));
            if (r.gain.moving()) {
                for (int i = 0; i < n; ++i) { float g = r.gain.next(); dl[i] += t.tmp[0][i] * g; dr[i] += t.tmp[1][i] * g; }
            } else {
                float g = r.gain.value();
                for (int i = 0; i < n; ++i) { dl[i] += t.tmp[0][i] * g; dr[i] += t.tmp[1][i] * g; }
            }
            r.lastLane = r.gain.value();
        }
        r.fresh = false;
    }
}

// ---- audio clips ----------------------------------------------------------

void Processor::mixClip(const AudioClipRt& c, int64_t t, int n, float* l, float* r, int worker) {
    int64_t a = std::max(t, c.start), b = std::min(t + n, c.end);
    if (a >= b || !c.src || c.src->frames <= 0) return;
    int m = (int)(b - a);
    float *ol = l + (a - t), *orr = r + (a - t);
    AudioSource& src = *c.src;
    Scratch& sc = scratch_[(size_t)worker];
    int64_t frames = src.frames, first = (int64_t)std::floor(c.offset), region = frames - first;
    if (c.loop && region <= 0) return;
    // Copies [p, p + cnt) counted in the direction of play.
    auto fetch = [&](int64_t p, int cnt) {
        int i = 0;
        while (i < cnt) {
            int64_t q = p + i;
            int run = cnt - i;
            if (c.loop && q >= frames) {
                q = first + (q - first) % region;
                run = (int)std::min<int64_t>(run, frames - q);
            } else if (c.loop) {
                run = (int)std::min<int64_t>(run, frames - q);
            }
            bool ok;
            if (c.reverse) {
                ok = src.fetch(frames - q - run, run, &sc.l[(size_t)i], &sc.r[(size_t)i], offline_);
                std::reverse(&sc.l[(size_t)i], &sc.l[(size_t)i] + run);
                std::reverse(&sc.r[(size_t)i], &sc.r[(size_t)i] + run);
            } else {
                ok = src.fetch(q, run, &sc.l[(size_t)i], &sc.r[(size_t)i], offline_);
            }
            if (!ok) starved_.fetch_add(1, std::memory_order_relaxed);
            i += run;
        }
    };
    double p0 = c.offset + (double)(a - c.start) * c.ratio;
    auto gainAt = [&](int64_t f) {
        float g = c.gain;
        if (f - c.start < c.fadeIn) g *= (float)std::sin(kPi / 2 * (double)(f - c.start) / (double)c.fadeIn);
        if (c.end - f < c.fadeOut) g *= (float)std::sin(kPi / 2 * (double)(c.end - f) / (double)c.fadeOut);
        return g;
    };
    bool faded = a - c.start < c.fadeIn || c.end - b < c.fadeOut;
    if (c.ratio == 1.0 && p0 == std::floor(p0)) {
        fetch((int64_t)p0, m);
        if (!faded && c.gain == 1.0f) for (int i = 0; i < m; ++i) { ol[i] += sc.l[(size_t)i]; orr[i] += sc.r[(size_t)i]; }
        else for (int i = 0; i < m; ++i) { float g = faded ? gainAt(a + i) : c.gain; ol[i] += sc.l[(size_t)i] * g; orr[i] += sc.r[(size_t)i] * g; }
        return;
    }
    const Sinc& si = Sinc::get();
    int reach = Sinc::reach(c.ratio) + 1;
    int64_t lo = (int64_t)std::floor(p0) - reach, hi = (int64_t)std::floor(p0 + (m - 1) * c.ratio) + reach + 1;
    if (hi - lo > (int64_t)sc.l.size()) return;
    fetch(lo, (int)(hi - lo));
    bool mono = src.channels == 1;
    for (int i = 0; i < m; ++i) {
        double p = c.offset + (double)(a - c.start + i) * c.ratio;
        int64_t ip = (int64_t)std::floor(p);
        double f = p - (double)ip;
        float g = faded ? gainAt(a + i) : c.gain;
        float x = si.at(&sc.l[(size_t)(ip - lo)], f, c.ratio);
        ol[i] += x * g;
        orr[i] += (mono ? x : si.at(&sc.r[(size_t)(ip - lo)], f, c.ratio)) * g;
    }
}

void Processor::mixClips(const TrackSeq& q, int64_t t, int n, float* l, float* r, int worker, Pick pick, int64_t edge) {
    auto it = std::lower_bound(q.clips.begin(), q.clips.end(), t + n, [](const AudioClipRt& c, int64_t f) { return c.start < f; });
    for (size_t i = (size_t)(it - q.clips.begin()); i-- > 0 && q.clipEnd[i] > t;) {
        const AudioClipRt& c = q.clips[i];
        if (c.end <= t || (pick == Pick::Before && c.start >= edge) || (pick == Pick::From && c.start < edge)) continue;
        mixClip(c, t, n, l, r, worker);
    }
}

void Processor::renderClips(const SnapNode& nd, TrackRt& t, const Span* sp, int ns, int worker) {
    const TrackSeq& q = *nd.seq;
    if (q.clips.empty()) { t.tailLeft = 0; return; }
    for (int k = 0; k < ns; ++k) {
        const Span& s = sp[k];
        if (s.jump) {
            t.tailLeft = 0;
            t.fadeDone = kDeclick;
            if (s.declick) {
                if (s.prevMoving) { t.tailLeft = kDeclick; t.tailPos = s.prev; }
                if (s.moving) { t.fadeDone = 0; t.fadeFrom = s.t; }
            }
        }
        float *l = t.work[0] + s.off, *r = t.work[1] + s.off;
        if (s.moving && !s.silent) {
            int m = std::min(s.n, kDeclick - t.fadeDone);
            if (m > 0) {
                // Only clips entered in the middle are faded in; one that
                // begins here keeps its attack.
                memset(t.tmp[0], 0, (size_t)m * sizeof(float));
                memset(t.tmp[1], 0, (size_t)m * sizeof(float));
                mixClips(q, s.t, m, t.tmp[0], t.tmp[1], worker, Pick::Before, t.fadeFrom);
                for (int i = 0; i < m; ++i) {
                    float g = (float)(t.fadeDone + i + 1) / kDeclick;
                    l[i] += t.tmp[0][i] * g; r[i] += t.tmp[1][i] * g;
                }
                mixClips(q, s.t, m, l, r, worker, Pick::From, t.fadeFrom);
                t.fadeDone += m;
            }
            if (s.n > m) mixClips(q, s.t + m, s.n - m, l + m, r + m, worker, Pick::All, 0);
        }
        if (t.tailLeft > 0) {
            int m = std::min(s.n, t.tailLeft);
            memset(t.tmp[0], 0, (size_t)m * sizeof(float));
            memset(t.tmp[1], 0, (size_t)m * sizeof(float));
            mixClips(q, t.tailPos, m, t.tmp[0], t.tmp[1], worker, Pick::Before, t.tailPos);
            for (int i = 0; i < m; ++i) {
                float g = (float)(t.tailLeft - i) / (kDeclick + 1);
                l[i] += t.tmp[0][i] * g; r[i] += t.tmp[1][i] * g;
            }
            t.tailLeft -= m;
            t.tailPos += m;
        }
    }
}

// ---- notes ----------------------------------------------------------------

// `channel` carries the order among events of the same frame until they are
// sorted; it is cleared afterwards.
void Processor::addNote(TrackRt& t, int frame, NoteEvent::Type type, const ActiveNote& a, float bend, int16_t order) {
    size_t room = type == NoteEvent::On || type == NoteEvent::Tune ? 3400 : t.notes.capacity();
    if (t.notes.size() < room) t.notes.push_back({frame, type, a.voice, a.key, a.vel, a.cents + bend, order});
}

// After an edit or a tempo change the sounding notes are looked up again: a
// moved end is taken over, a deleted note stops, everything else rings on.
void Processor::reanchor(const SnapNode& nd, TrackRt& t, int frame) {
    const TrackSeq& q = *nd.seq;
    for (size_t i = 0; i < t.active.size();) {
        ActiveNote& a = t.active[i];
        if (!a.seq) { ++i; continue; }
        int64_t f = snap_->tempo.beatToFrame(a.beat, snap_->sampleRate);
        auto it = std::lower_bound(q.notes.begin(), q.notes.end(), f - 1, [](const SeqNote& s, int64_t v) { return s.start < v; });
        bool found = false;
        for (; it != q.notes.end() && it->start <= f + 1; ++it)
            if (it->key == a.key && it->cents == a.cents && std::fabs(it->beat - a.beat) < 1e-6) { a.end = it->end; found = true; break; }
        if (found) { ++i; continue; }
        addNote(t, frame, NoteEvent::Off, a, t.seqBend, 0);
        t.active.erase(t.active.begin() + (long)i);
    }
}

void Processor::gatherNotes(const SnapNode& nd, TrackRt& t, const Span* sp, int ns) {
    const TrackSeq& q = *nd.seq;
    t.notes.clear();
    t.ccs.clear();
    t.wheel.clear();
    for (auto& e : t.liveNotes) {
        t.notes.push_back(e);
        t.notes.back().frame = std::min(e.frame, segN_ - 1);
        t.notes.back().channel = (int16_t)(e.frame ? 5 : 1);
    }
    t.liveNotes.clear();
    for (auto& e : t.liveCcs) {
        t.wheel.push_back(e);
        if (e.cc != 129) t.ccs.push_back(e);
    }
    t.liveCcs.clear();
    if (q.gen != t.seqGen) {
        reanchor(nd, t, 0);
        t.seqGen = q.gen;
    }
    auto bendTo = [&](int frame, float v) {
        float c = v * 200.0f;
        if (c == t.seqBend) return;
        t.seqBend = c;
        for (auto& a : t.active) if (a.seq) addNote(t, frame, NoteEvent::Tune, a, c, 2);
        if (t.wheel.size() < t.wheel.capacity()) t.wheel.push_back({frame, 0, 129, clamp(v, -1.0f, 1.0f)});
    };
    auto cc = [&](int frame, int16_t num, float v) {
        if (num == 129) { bendTo(frame, v); return; }
        if (t.ccs.size() < t.ccs.capacity()) t.ccs.push_back({frame, 0, num, v});
        if (t.wheel.size() < t.wheel.capacity()) t.wheel.push_back({frame, 0, num, v});
    };
    auto start = [&](const SeqNote& s, int frame) {
        if (t.active.size() >= t.active.capacity()) return;
        ActiveNote a{t.nextVoice, s.key, true, s.cents, s.vel, s.end, s.beat};
        t.nextVoice = t.nextVoice == INT32_MAX ? 0x40000000 : t.nextVoice + 1;
        t.active.push_back(a);
        addNote(t, frame, NoteEvent::On, a, t.seqBend, 3);
    };
    for (int k = 0; k < ns; ++k) {
        const Span& s = sp[k];
        if (s.jump) {
            if (s.retime) {
                reanchor(nd, t, s.off);
            } else {
                for (size_t i = 0; i < t.active.size();) {
                    if (!t.active[i].seq) { ++i; continue; }
                    addNote(t, s.off, NoteEvent::Off, t.active[i], t.seqBend, 0);
                    t.active.erase(t.active.begin() + (long)i);
                }
                if (s.moving && !s.silent) {
                    bool wheel = false;
                    for (auto& lane : q.ccs) {
                        size_t i = (size_t)(std::lower_bound(lane.frame.begin(), lane.frame.end(), s.t) - lane.frame.begin());
                        wheel |= lane.cc == 129;
                        if (i > 0) cc(s.off, lane.cc, lane.value[i - 1]);
                        else if (lane.cc == 129) bendTo(s.off, 0);
                    }
                    if (!wheel) bendTo(s.off, 0);
                    size_t i = (size_t)(std::lower_bound(q.notes.begin(), q.notes.end(), s.t, [](const SeqNote& a, int64_t f) { return a.start < f; }) - q.notes.begin());
                    while (i-- > 0 && q.noteEnd[i] > s.t) if (q.notes[i].end > s.t) start(q.notes[i], s.off);
                }
            }
        }
        if (!s.moving || s.silent) continue;
        int64_t e = s.t + s.n;
        for (auto& lane : q.ccs)
            for (size_t i = (size_t)(std::lower_bound(lane.frame.begin(), lane.frame.end(), s.t) - lane.frame.begin()); i < lane.frame.size() && lane.frame[i] < e; ++i)
                cc(s.off + (int)(lane.frame[i] - s.t), lane.cc, lane.value[i]);
        auto it = std::lower_bound(q.notes.begin(), q.notes.end(), s.t, [](const SeqNote& a, int64_t f) { return a.start < f; });
        for (; it != q.notes.end() && it->start < e; ++it) start(*it, s.off + (int)(it->start - s.t));
        for (size_t i = 0; i < t.active.size();) {
            ActiveNote& a = t.active[i];
            if (!a.seq || a.end >= e) { ++i; continue; }
            addNote(t, s.off + (int)std::max<int64_t>(0, a.end - s.t), NoteEvent::Off, a, t.seqBend, 0);
            t.active.erase(t.active.begin() + (long)i);
        }
    }
    // Nearly sorted already, so insertion sort is quick; it is also stable and
    // never allocates.
    auto less = [](const NoteEvent& a, const NoteEvent& b) { return a.frame != b.frame ? a.frame < b.frame : a.channel < b.channel; };
    for (size_t i = 1; i < t.notes.size(); ++i) {
        NoteEvent x = t.notes[i];
        size_t j = i;
        for (; j > 0 && less(x, t.notes[j - 1]); --j) t.notes[j] = t.notes[j - 1];
        t.notes[j] = x;
    }
    for (auto& e : t.notes) e.channel = 0;
    for (auto* v : {&t.ccs, &t.wheel})
        for (size_t i = 1; i < v->size(); ++i) {
            CcEvent x = (*v)[i];
            size_t j = i;
            for (; j > 0 && x.frame < (*v)[j - 1].frame; --j) (*v)[j] = (*v)[j - 1];
            (*v)[j] = x;
        }
}

// ---- effects --------------------------------------------------------------

void Processor::runFx(const SnapNode& nd, TrackRt& t, const Span* sp) {
    if (nd.fx.empty()) return;
    const Snapshot& s = *snap_;
    const int n = segN_;
    TransportInfo ti{};
    double beat = s.tempo.frameToBeat(sp[0].t, s.sampleRate);
    auto bar = s.tempo.barAt(beat);
    ti.sampleRate = s.sampleRate;
    ti.bpm = s.tempo.bpmAt(beat);
    ti.ppqPos = beat;
    ti.barStartPpq = bar.start;
    ti.loopStartPpq = s.loopStartBeat;
    ti.loopEndPpq = s.loopEndBeat;
    ti.samplePos = sp[0].t;
    ti.numerator = bar.num;
    ti.denominator = bar.den;
    ti.playing = sp[0].moving;
    ti.recording = record_;
    ti.looping = s.loopOn;
    for (const SnapFx& f : nd.fx) {
        FxRt& x = *f.rt;
        if (x.fresh) { x.wet.setTime(s.sampleRate, 15); x.wet.snap(x.bypass.load() || x.dead.load() ? 0.0f : 1.0f); x.fresh = false; }
        x.wet.set(x.bypass.load(std::memory_order_relaxed) || x.dead.load(std::memory_order_relaxed) ? 0.0f : 1.0f);

        t.params.clear();
        if (!f.lanes.empty()) {
            Span ps[kSpanMax];
            int np = spans(nd.latencyIn + f.latencyBefore, n, ps);
            for (int k = 0; k < np; ++k) {
                const Span& q = ps[k];
                for (int li : f.lanes) {
                    const Lane& ln = (*nd.lanes)[(size_t)li];
                    auto put = [&](int off, float v) { if (t.params.size() < t.params.capacity()) t.params.push_back({off, ln.param, clamp((double)v, 0.0, 1.0)}); };
                    if (q.jump || (k == 0 && newSnap_)) put(q.off, ln.at(q.t));
                    if (!q.moving) continue;
                    int64_t g = q.t + ((kGrid - (q.t % kGrid)) % kGrid);
                    for (; g < q.t + q.n; g += kGrid) {
                        float v = ln.at(g);
                        if (v != ln.at(g - kGrid)) put(q.off + (int)(g - q.t), v);
                    }
                }
            }
            for (size_t i = 1; i < t.params.size(); ++i) {
                ParamEvent e = t.params[i];
                size_t j = i;
                for (; j > 0 && e.frame < t.params[j - 1].frame; --j) t.params[j] = t.params[j - 1];
                t.params[j] = e;
            }
        }

        bool run = !x.dead.load(std::memory_order_relaxed) && (x.wet.value() > 0 || x.wet.moving());
        if (run) {
            const float* in[4] = {t.work[0], t.work[1], t.work[2], t.work[3]};
            float* out[2] = {t.fxOut[0], t.fxOut[1]};
            memset(out[0], 0, (size_t)n * sizeof(float));
            memset(out[1], 0, (size_t)n * sizeof(float));
            bool w = x.bendAsCc.load(std::memory_order_relaxed);
            const auto& cv = w ? t.wheel : t.ccs;
            ProcessData pd{n, in, out, nd.sidechain ? 4 : 2, 2, t.notes.data(), (int)t.notes.size(), t.params.data(), (int)t.params.size(), cv.data(), (int)cv.size(), &ti};
            x.plug->process(pd);
#if defined(__SSE2__)
            _mm_setcsr(_mm_getcsr() | 0x8040);  // some plug-ins switch denormals back on
#endif
            // One bad number would stay in every filter and reverb behind it.
            float worst = 0;
            bool nan = false;
            for (int c = 0; c < 2; ++c)
                for (int i = 0; i < n; ++i) { float v = std::fabs(out[c][i]); nan |= !(v <= 1e6f); worst = std::max(worst, v); }
            if (nan) {
                memset(out[0], 0, (size_t)n * sizeof(float));
                memset(out[1], 0, (size_t)n * sizeof(float));
                x.bad.store(true, std::memory_order_relaxed);
            }
        }
        // The dry signal is delayed by the plug-in's latency, so switching the
        // effect off changes nothing in time.
        if (f.latency > 0 && f.dry) f.dry->process(t.work[0], t.work[1], t.work[0], t.work[1], n, f.latency);
        if (!run) continue;
        bool moving = x.wet.moving();
        if (x.instrument) {
            for (int i = 0; i < n; ++i) { float g = moving ? x.wet.next() : 1.0f; t.work[0][i] += t.fxOut[0][i] * g; t.work[1][i] += t.fxOut[1][i] * g; }
        } else if (moving) {
            for (int i = 0; i < n; ++i) {
                float g = x.wet.next();
                t.work[0][i] += (t.fxOut[0][i] - t.work[0][i]) * g;
                t.work[1][i] += (t.fxOut[1][i] - t.work[1][i]) * g;
            }
        } else {
            std::swap(t.work[0], t.fxOut[0]);
            std::swap(t.work[1], t.fxOut[1]);
        }
    }
}

// ---- fader ----------------------------------------------------------------

static float curveOf(int c, float v) {
    switch (c) {
    case 0: return v * v * v;
    case 1: return v == 0 ? 1.0f : (float)(std::sqrt(2.0) * std::cos((v + 1) * kPi / 4));
    case 2: return v == 0 ? 1.0f : (float)(std::sqrt(2.0) * std::sin((v + 1) * kPi / 4));
    default: return v >= 0.5f ? 0.0f : 1.0f;
    }
}

void Processor::fillLane(const Lane& ln, const Span* sp, int ns, Curve c, float* out, float& last, bool fresh) {
    for (int k = 0; k < ns; ++k) {
        const Span& s = sp[k];
        float* o = out + s.off;
        if (s.moving) {
            for (int i = 0; i < s.n;) {
                int64_t t = s.t + i, cell = t - (((t % kGrid) + kGrid) % kGrid);
                float a = curveOf((int)c, ln.at(cell)), b = curveOf((int)c, ln.at(cell + kGrid));
                int m = (int)std::min<int64_t>(s.n - i, cell + kGrid - t);
                for (int j = 0; j < m; ++j) o[i + j] = a + (b - a) * (float)(t - cell + j) / kGrid;
                i += m;
            }
        } else {
            std::fill(o, o + s.n, curveOf((int)c, ln.at(s.t)));
        }
        float d = last - o[0];
        if (!fresh && std::fabs(d) > 0.05f) {  // more than one step of a ramp across a grid cell: a jump
            int m = std::min(s.n, 128);
            for (int i = 0; i < m; ++i) o[i] += d * (1.0f - (float)(i + 1) / (float)m);
        }
        last = o[s.n - 1];
        fresh = false;
    }
}

void Processor::fader(const SnapNode& nd, TrackRt& t) {
    const int n = segN_;
    const double sr = snap_->sampleRate;
    float vol = t.vol.load(std::memory_order_relaxed), pan = t.pan.load(std::memory_order_relaxed), width = t.width.load(std::memory_order_relaxed);
    float audible = t.audible.load(std::memory_order_relaxed) ? 1.0f : 0.0f;
    float mute = audible * (nd.laneMute < 0 && t.mute.load(std::memory_order_relaxed) ? 0.0f : 1.0f);
    Ramp* ramps[5] = {&t.rVol, &t.rMute, &t.rL, &t.rR, &t.rWidth};
    const float target[5] = {vol, mute, curveOf(1, pan), curveOf(2, pan), width};
    for (int i = 0; i < 5; ++i) {
        if (t.fresh) { ramps[i]->setTime(sr, 10); ramps[i]->snap(target[i]); }
        else ramps[i]->set(target[i]);
    }
    bool lanes = nd.laneVol >= 0 || nd.lanePan >= 0 || nd.laneMute >= 0;
    bool moving = false;
    for (auto* r : ramps) moving |= r->moving();
    const float *il = t.pre[0], *ir = t.pre[1];
    float *ol = t.post[0], *orr = t.post[1];
    if (!lanes && !moving) {
        float g = t.rVol.value() * t.rMute.value(), a = 0.5f * (1 + t.rWidth.value()), b = 0.5f * (1 - t.rWidth.value());
        float gl = g * t.rL.value(), gr = g * t.rR.value();
        if (b == 0) for (int i = 0; i < n; ++i) { ol[i] = il[i] * gl; orr[i] = ir[i] * gr; }
        else for (int i = 0; i < n; ++i) { float l = il[i], r = ir[i]; ol[i] = (l * a + r * b) * gl; orr[i] = (r * a + l * b) * gr; }
        for (int i = 0; i < 4; ++i) t.lastArr[i] = ramps[i]->value();
        return;
    }
    Span sp[kSpanMax];
    int ns = spans(nd.latencyOut, n, sp);
    auto fill = [&](int k, int lane, Curve c) {
        if (lane >= 0) {
            fillLane((*nd.lanes)[(size_t)lane], sp, ns, c, t.arr[k], t.lastArr[k], t.fresh);
            if (c == Curve::Mute) {
                for (int i = 0; i < n; ++i) t.arr[k][i] *= ramps[k]->next();
            } else {
                ramps[k]->snap(t.lastArr[k]);
            }
        } else {
            for (int i = 0; i < n; ++i) t.arr[k][i] = ramps[k]->next();
            t.lastArr[k] = ramps[k]->value();
        }
    };
    fill(0, nd.laneVol, Curve::Cube);
    fill(1, nd.laneMute, Curve::Mute);
    fill(2, nd.lanePan, Curve::PanL);
    fill(3, nd.lanePan, Curve::PanR);
    for (int i = 0; i < n; ++i) {
        float w = t.rWidth.next(), a = 0.5f * (1 + w), b = 0.5f * (1 - w);
        float g = t.arr[0][i] * t.arr[1][i], l = il[i], r = ir[i];
        ol[i] = (l * a + r * b) * g * t.arr[2][i];
        orr[i] = (r * a + l * b) * g * t.arr[3][i];
    }
}

// ---- metronome ------------------------------------------------------------

void Processor::click(float* l, float* r, int n) {
    const Snapshot& s = *snap_;
    if (!s.metronome.on && state_ != PlayState::CountIn && click_.env <= 0) return;
    Span sp[kSpanMax];
    int ns = spans(s.latency, n, sp);
    int at = 0;
    auto run = [&](int to) {
        for (; at < to; ++at) {
            if (click_.env < 1e-4f) { click_.env = 0; at = to; return; }
            float v = (float)std::sin(click_.phase) * click_.env;
            click_.phase += click_.inc;
            click_.env *= click_.dec;
            l[at] += v;
            r[at] += v;
        }
    };
    for (int k = 0; k < ns; ++k) {
        const Span& q = sp[k];
        if (!q.moving || (!s.metronome.on && !q.silent)) continue;
        double b = s.tempo.frameToBeat(q.t, s.sampleRate);
        auto bar = s.tempo.barAt(b - 1e-6);
        int unit = std::max(0, (int)std::floor(bar.beatInBar * bar.den / 4 - 1e-3));
        for (int guard = 0; guard < 4096; ++guard) {
            if (unit >= bar.num) { bar = s.tempo.barAt(s.tempo.barToBeat(bar.bar + 1) + 1e-6); unit = 0; }
            int64_t f = s.tempo.beatToFrame(bar.start + unit * 4.0 / bar.den, s.sampleRate);
            if (f >= q.t + q.n) break;
            if (f >= q.t) {
                run(q.off + (int)(f - q.t));
                const auto& ac = s.metronome.accents;
                float a = ac.empty() ? (unit == 0 ? 1.0f : 0.6f) : ac[(size_t)unit % ac.size()];
                if (a > 0) {
                    double hz = a > 0.85f ? 1760 : (a > 0.45f ? 1320 : 990);
                    click_.phase = 0;
                    click_.inc = 2 * kPi * hz / s.sampleRate;
                    click_.dec = (float)std::exp(-1.0 / (0.012 * s.sampleRate));
                    click_.env = a * s.metronome.volume;
                }
            }
            ++unit;
        }
    }
    run(n);
}

}  // namespace mq
