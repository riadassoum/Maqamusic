#include "recorder.h"
#include <cstring>
#include <ctime>

namespace mq {

Recorder::~Recorder() { proc_.setTap(nullptr); }

bool Recorder::begin(const Setup& s, std::string& err) {
    set_ = s;
    passes_.clear();
    early_.clear();
    stopped_ = begun_ = false;
    count_ = 0;
    RecEvent e;
    while (proc_.recorded.pop(e)) {}
    if (!s.audio.empty()) {
        if (s.inputChannels < 1) { err = "No recording device is open, so audio tracks cannot record."; return false; }
        if (!makeDirsUtf8(s.dir)) { err = "The recording folder could not be created: " + s.dir; return false; }
        // Twelve seconds outlast any pause of the main thread short of a hang.
        ringFrames_ = (int64_t)(s.rate * 12);
        ring_.assign((size_t)(ringFrames_ * s.inputChannels), 0.0f);
        written_ = 0;
        seen_ = false;
        proc_.setTap(this);
    }
    active_ = true;
    return true;
}

void Recorder::push(int64_t stream, const float* const* in, int ch, int n) noexcept {
    ch = std::min(ch, set_.inputChannels);
    for (int i = 0; i < n; ++i) {
        size_t o = (size_t)((stream + i) % ringFrames_) * (size_t)set_.inputChannels;
        for (int c = 0; c < ch; ++c) ring_[o + (size_t)c] = in[c][i];
    }
    written_.store(stream + n, std::memory_order_release);
    seen_.store(true, std::memory_order_release);
}

MidiTake& Recorder::take(Pass& p, uint32_t track, const TempoMap& t) {
    auto it = p.tracks.find(track);
    if (it == p.tracks.end()) it = p.tracks.emplace(track, MidiTake{track, p.index, t.frameToBeat(p.start, set_.rate), 0, {}, {}}).first;
    return it->second;
}
void Recorder::closeNote(Pass& p, const Open& o, int64_t frame, const TempoMap& t) {
    MidiTake& m = take(p, o.track, t);
    frame = std::max(clamp(frame, p.start, p.end), o.frame + 1);
    double a = t.frameToBeat(o.frame, set_.rate), b = t.frameToBeat(frame, set_.rate);
    m.notes.push_back({a - m.start, b - a, o.key, o.cents, o.vel});
}

void Recorder::event(const RecEvent& e, const TempoMap& t) {
    const int64_t near = (int64_t)(set_.rate * 0.06);
    if (e.type == RecEvent::PassStart) {
        auto p = std::make_unique<Pass>();
        p->index = count_++;
        p->start = e.frame;
        p->stream = p->cursor = e.stream;
        passes_.push_back(std::move(p));
        auto early = std::move(early_);
        early_.clear();
        for (auto& x : early)
            if (x.type != RecEvent::NoteOn || x.frame > e.frame - 4 * near) event(x, t);
        return;
    }
    if (e.type == RecEvent::Stopped) { stopped_ = true; stopStream_ = e.stream; return; }
    if (passes_.empty()) { early_.push_back(e); return; }
    if (e.type == RecEvent::PassEnd) {
        passes_.back()->end = std::max(e.frame, passes_.back()->start + 1);
        passes_.back()->streamEnd = std::max(e.stream, passes_.back()->stream + 1);
        return;
    }
    // What is heard lags behind the graph: just after the loop has wrapped, a
    // key can still belong to the end of the pass before.
    Pass* p = passes_.back().get();
    int64_t f = e.frame;
    if (f < p->start && passes_.size() > 1) {
        Pass* q = passes_[passes_.size() - 2].get();
        bool anticipates = e.type == RecEvent::NoteOn && p->start - f <= near;
        bool mine = false;
        if (e.type == RecEvent::NoteOff) for (auto& o : p->open) mine |= o.voice == e.voice && o.track == e.track;
        if (!anticipates && !mine && !q->midiDone && q->end != INT64_MAX) { f = q->end - (p->start - f); p = q; }
    }
    if (e.type != RecEvent::NoteOff && p->end != INT64_MAX && f >= p->end) return;  // after a punch-out
    f = std::max(f, p->start);
    if (e.type == RecEvent::NoteOn) {
        p->open.push_back({e.track, e.voice, f, e.key, e.cents, e.value});
    } else if (e.type == RecEvent::NoteOff) {
        for (size_t i = 0; i < p->open.size(); ++i)
            if (p->open[i].voice == e.voice && p->open[i].track == e.track) {
                closeNote(*p, p->open[i], f, t);
                p->open.erase(p->open.begin() + (long)i);
                break;
            }
    } else {
        MidiTake& m = take(*p, e.track, t);
        bool bend = e.type == RecEvent::Bend;
        m.ccs.push_back({t.frameToBeat(f, set_.rate) - m.start, bend ? 129 : (int)e.cc, bend ? e.cents / 200.0f : e.value});
    }
}

void Recorder::writeAudio(Pass& p, bool gone) {
    if (p.audioDone) return;
    if (set_.audio.empty()) { p.audioDone = true; return; }
    if (p.files.empty()) {
        char stamp[32];
        time_t now = time(nullptr);
        strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", localtime(&now));
        for (auto& a : set_.audio) {
            std::string nm;
            for (char c : a.name) nm += (unsigned char)c < 32 || strchr("<>:\"/\\|?*", c) ? '_' : c;
            char tail[48];
            snprintf(tail, sizeof tail, " %s-%d.wav", stamp, ++takeNo_);
            std::string path = set_.dir + "/" + (nm.empty() ? "Take" : nm) + tail, err;
            p.files.push_back(AudioWriter::create(path, FileFormat::Wav24, (int)set_.rate, a.channel == 0 && set_.inputChannels > 1 ? 2 : 1, false, err));
            p.names.push_back(p.files.back() ? path : "");
        }
    }
    int64_t have = seen_.load(std::memory_order_acquire) ? written_.load(std::memory_order_acquire) : p.cursor;
    // The input that belongs to the end of the pass arrives a round trip later.
    int64_t until = p.streamEnd == INT64_MAX ? INT64_MAX : p.streamEnd + set_.roundTrip;
    int64_t to = std::min(have, until);
    int ic = set_.inputChannels;
    while (p.cursor < to) {
        int n = (int)std::min<int64_t>(2048, to - p.cursor);
        for (size_t k = 0; k < set_.audio.size(); ++k) {
            if (!p.files[k]) continue;
            int ch = set_.audio[k].channel, oc = ch == 0 && ic > 1 ? 2 : 1;
            int first = ch == 0 ? 0 : std::min(ch - 1, ic - 1);
            tmp_.resize((size_t)(n * oc));
            for (int i = 0; i < n; ++i)
                for (int c = 0; c < oc; ++c) tmp_[(size_t)(i * oc + c)] = ring_[(size_t)((p.cursor + i) % ringFrames_) * (size_t)ic + (size_t)(first + c)];
            p.files[k]->write(tmp_.data(), n);
        }
        p.cursor += n;
    }
    if (p.streamEnd != INT64_MAX && (p.cursor >= until || gone)) {
        for (auto& f : p.files) if (f) f->close();
        p.audioDone = true;
    }
}

bool Recorder::poll(const TempoMap& t, const std::function<void(const MidiTake&)>& midi, const std::function<void(const AudioTake&)>& audio, bool gone) {
    if (!active_) return false;
    RecEvent e;
    while (proc_.recorded.pop(e)) event(e, t);
    if (gone && !stopped_) {
        stopped_ = true;
        if (!passes_.empty() && passes_.back()->end == INT64_MAX) {
            passes_.back()->end = proc_.position();
            passes_.back()->streamEnd = proc_.stream();
        }
    }
    int64_t late = (int64_t)(set_.rate * 0.35);
    for (size_t i = 0; i < passes_.size();) {
        Pass& p = *passes_[i];
        writeAudio(p, gone);
        if (!p.midiDone && p.end != INT64_MAX && (stopped_ || gone || proc_.stream() > p.streamEnd + late)) {
            for (auto& o : p.open) closeNote(p, o, p.end, t);
            p.open.clear();
            p.midiDone = true;
            for (auto& kv : p.tracks) {
                MidiTake& m = kv.second;
                m.len = t.frameToBeat(p.end, set_.rate) - m.start;
                std::stable_sort(m.notes.begin(), m.notes.end(), [](const RecordedNote& a, const RecordedNote& b) { return a.p < b.p; });
                if (!m.notes.empty() || !m.ccs.empty()) midi(m);
            }
        }
        if (p.midiDone && p.audioDone) {
            for (size_t k = 0; k < p.files.size(); ++k)
                if (!p.names[k].empty()) {
                    double a = t.frameToBeat(p.start, set_.rate);
                    audio({set_.audio[k].id, p.names[k], p.index, a, set_.roundTrip / set_.rate, t.frameToBeat(p.end, set_.rate) - a});
                }
            passes_.erase(passes_.begin() + (long)i);
        } else {
            ++i;
        }
    }
    if (stopped_ && passes_.empty()) {
        if (!set_.audio.empty()) {
            proc_.setTap(nullptr);
            // A callback that already fetched the pointer may still be writing.
            uint64_t w = proc_.epoch();
            while (!Processor::passed(w, proc_.epoch())) std::this_thread::yield();
        }
        active_ = false;
        return true;
    }
    return false;
}

}  // namespace mq
