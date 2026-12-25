#include "streamer.h"

namespace mq {

// Calls f(page) for every page that clip c reads while the timeline runs
// through [a, b).
template <class F> void Streamer::pages(const AudioClipRt& c, int64_t a, int64_t b, F f) {
    a = std::max(a, c.start); b = std::min(b, c.end);
    if (a >= b || !c.src || !c.src->pageCount()) return;
    int64_t total = c.src->frames, first = (int64_t)std::floor(c.offset), region = total - first;
    if (c.loop && region <= 0) return;
    int64_t p = (int64_t)std::floor(c.offset + (double)(a - c.start) * c.ratio) - 600;
    int64_t e = (int64_t)std::ceil(c.offset + (double)(b - c.start) * c.ratio) + 600;
    if (c.loop) p = std::max(p, first);
    int64_t last = -1;
    for (; p < e; p += AudioSource::kPage / 4) {
        for (int64_t q : {p, std::min(p + AudioSource::kPage / 4, e)}) {
            if (c.loop && q >= total) q = first + (q - first) % region;
            if (q < 0 || q >= total) continue;
            if (c.reverse) q = total - 1 - q;
            int64_t pg = q / AudioSource::kPage;
            if (pg != last) f(pg);
            last = pg;
        }
    }
}

Streamer::Streamer(Processor& p) : proc_(p), plan_(std::make_shared<Plan>()) { th_ = std::thread([this] { run(); }); }
Streamer::~Streamer() {
    { std::lock_guard<std::mutex> g(m_); quit_ = true; }
    cv_.notify_all();
    th_.join();
    for (auto& d : grave_) AudioSource::freePage(d.first);
}
void Streamer::setPlan(Plan p) {
    auto n = std::make_shared<const Plan>(std::move(p));
    { std::lock_guard<std::mutex> g(m_); plan_.swap(n); }
    cv_.notify_all();
}
void Streamer::prime(int64_t pos, double seconds) {
    std::shared_ptr<const Plan> pl;
    { std::lock_guard<std::mutex> g(m_); pl = plan_; }
    for (auto& s : pl->seqs)
        for (auto& c : s->clips)
            pages(c, pos, pos + (int64_t)(seconds * pl->rate), [&](int64_t i) { c.src->loadPage(i); });
    hint_ = pos;
    hintLeft_ = 40;
    cv_.notify_all();
}

void Streamer::run() {
    for (;;) {
        std::shared_ptr<const Plan> pl;
        {
            std::unique_lock<std::mutex> g(m_);
            bool busy = hintLeft_.load() > 0 || (proc_.state() != PlayState::Stopped && proc_.state() != PlayState::Paused);
            cv_.wait_for(g, std::chrono::milliseconds(busy ? 15 : 100));
            if (quit_) return;
            pl = plan_;
        }
        uint64_t now = proc_.epoch();
        for (size_t i = 0; i < grave_.size();) {
            if (Processor::passed(grave_[i].second, now)) { AudioSource::freePage(grave_[i].first); grave_[i] = grave_.back(); grave_.pop_back(); }
            else ++i;
        }
        ++tick_;
        // Nearest first: half a second of everything, then the next half.
        auto slice = [&](int64_t a, int64_t b) {
            for (auto& s : pl->seqs)
                for (auto& c : s->clips)
                    pages(c, a, b, [&](int64_t i) {
                        c.src->lastUse[(size_t)i] = tick_;
                        if (!c.src->page(i)) c.src->loadPage(i);
                    });
        };
        int64_t half = (int64_t)(pl->rate / 2), pos = proc_.position();
        if (hintLeft_.load() > 0) { --hintLeft_; for (int k = 0; k < 6; ++k) slice(hint_ + k * half, hint_ + (k + 1) * half); }
        for (int k = 0; k < 6 && pos != INT64_MIN; ++k) {       // no position yet before the first play
            slice(k ? pos + k * half : pos - half / 4, pos + (k + 1) * half);
            if (pl->loop && k < 3) slice(pl->loopStart + k * half, pl->loopStart + (k + 1) * half);
        }
        if (AudioSource::totalBytes.load() < kBudget) continue;
        for (auto& s : pl->seqs)
            for (auto& c : s->clips) {
                AudioSource& src = *c.src;
                for (int64_t i = 0; i < src.pageCount(); ++i)
                    if (src.page(i) && src.lastUse[(size_t)i] + 20 < tick_)
                        if (float* d = src.unlinkPage(i)) grave_.push_back({d, proc_.epoch()});
            }
    }
}

}  // namespace mq
