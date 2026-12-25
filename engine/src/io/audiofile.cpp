#include "audiofile.h"
#include <algorithm>
#include <cerrno>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include "core/util.h"
#define DR_WAV_IMPLEMENTATION
#define DR_WAV_NO_STDIO
#include "dr_wav.h"
#define DR_FLAC_IMPLEMENTATION
#define DR_FLAC_NO_STDIO
#include "dr_flac.h"
#define DR_MP3_IMPLEMENTATION
#define DR_MP3_NO_STDIO
#include "dr_mp3.h"
#ifdef _WIN32
#include <windows.h>
#else
#include <sys/stat.h>
#include <unistd.h>
#endif

namespace mq {

#ifdef _WIN32
static std::wstring widen(const std::string& s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), (int)s.size(), nullptr, 0);
    std::wstring w((size_t)n, L'\0');
    if (n) MultiByteToWideChar(CP_UTF8, 0, s.c_str(), (int)s.size(), &w[0], n);
    return w;
}
FILE* openUtf8(const std::string& p, const char* mode) { return _wfopen(widen(p).c_str(), widen(mode).c_str()); }
bool removeUtf8(const std::string& p) { return _wremove(widen(p).c_str()) == 0; }
bool renameUtf8(const std::string& a, const std::string& b) { return MoveFileExW(widen(a).c_str(), widen(b).c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_COPY_ALLOWED) != 0; }
static bool makeDir(const std::string& p) { return CreateDirectoryW(widen(p).c_str(), nullptr) || GetLastError() == ERROR_ALREADY_EXISTS; }
std::string tempDirUtf8() {
    wchar_t b[MAX_PATH + 2];
    DWORD n = GetTempPathW(MAX_PATH + 1, b);
    char o[4 * MAX_PATH];
    int m = WideCharToMultiByte(CP_UTF8, 0, b, (int)n, o, sizeof o, nullptr, nullptr);
    return std::string(o, (size_t)std::max(0, m));
}
std::string programDirUtf8() {
    std::wstring w(32768, L'\0');
    w.resize(GetModuleFileNameW(nullptr, &w[0], 32768));
    size_t k = w.find_last_of(L"\\/");
    if (k != std::wstring::npos) w.resize(k);
    int n = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), nullptr, 0, nullptr, nullptr);
    std::string o((size_t)std::max(0, n), '\0');
    if (n > 0) WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), &o[0], n, nullptr, nullptr);
    return o;
}
static int seek64(FILE* f, int64_t o, int w) { return _fseeki64(f, o, w); }
static int64_t tell64(FILE* f) { return _ftelli64(f); }
#else
FILE* openUtf8(const std::string& p, const char* mode) { return fopen(p.c_str(), mode); }
bool removeUtf8(const std::string& p) { return remove(p.c_str()) == 0; }
bool renameUtf8(const std::string& a, const std::string& b) { return rename(a.c_str(), b.c_str()) == 0; }
static bool makeDir(const std::string& p) { return mkdir(p.c_str(), 0777) == 0 || errno == EEXIST; }
std::string tempDirUtf8() { const char* t = getenv("TMPDIR"); return std::string(t ? t : "/tmp") + "/"; }
std::string programDirUtf8() {
    char b[4096];
    ssize_t n = readlink("/proc/self/exe", b, sizeof b);
    std::string s(b, (size_t)std::max<ssize_t>(0, n));
    return s.substr(0, s.find_last_of('/'));
}
static int seek64(FILE* f, int64_t o, int w) { return fseeko(f, o, w); }
static int64_t tell64(FILE* f) { return ftello(f); }
#endif

bool makeDirsUtf8(const std::string& dir) {
    for (size_t i = 1; i < dir.size(); ++i)
        if (dir[i] == '/' || dir[i] == '\\') makeDir(dir.substr(0, i));
    return dir.empty() || makeDir(dir);
}
int64_t fileSizeUtf8(const std::string& p) {
    FILE* f = openUtf8(p, "rb");
    if (!f) return -1;
    seek64(f, 0, SEEK_END);
    int64_t n = tell64(f);
    fclose(f);
    return n;
}

// ---- decoders ------------------------------------------------------------

template <class Origin> static int whence(Origin o, Origin set, Origin cur) { return o == set ? SEEK_SET : (o == cur ? SEEK_CUR : SEEK_END); }
static size_t cbRead(void* u, void* b, size_t n) { return fread(b, 1, n, (FILE*)u); }

struct WavDecoder : Decoder {
    FILE* f = nullptr;
    drwav w{};
    bool ok = false;
    ~WavDecoder() override { if (ok) drwav_uninit(&w); if (f) fclose(f); }
    static drwav_bool32 sk(void* u, int o, drwav_seek_origin w) { return seek64((FILE*)u, o, whence(w, DRWAV_SEEK_SET, DRWAV_SEEK_CUR)) == 0; }
    static drwav_bool32 tl(void* u, drwav_int64* c) { *c = tell64((FILE*)u); return *c >= 0; }
    bool init() {
        ok = drwav_init(&w, cbRead, sk, tl, f, nullptr) != 0;
        if (!ok) return false;
        rate = w.sampleRate; channels = w.channels; frames = (int64_t)w.totalPCMFrameCount;
        return true;
    }
    bool seek(int64_t p) override { return drwav_seek_to_pcm_frame(&w, (drwav_uint64)p) != 0; }
    int64_t read(float* o, int64_t n) override { return (int64_t)drwav_read_pcm_frames_f32(&w, (drwav_uint64)n, o); }
};
struct FlacDecoder : Decoder {
    FILE* f = nullptr;
    drflac* d = nullptr;
    ~FlacDecoder() override { if (d) drflac_close(d); if (f) fclose(f); }
    static drflac_bool32 sk(void* u, int o, drflac_seek_origin w) { return seek64((FILE*)u, o, whence(w, DRFLAC_SEEK_SET, DRFLAC_SEEK_CUR)) == 0; }
    static drflac_bool32 tl(void* u, drflac_int64* c) { *c = tell64((FILE*)u); return *c >= 0; }
    bool init() {
        d = drflac_open(cbRead, sk, tl, f, nullptr);
        if (!d) return false;
        rate = d->sampleRate; channels = d->channels; frames = (int64_t)d->totalPCMFrameCount;
        return true;
    }
    bool seek(int64_t p) override { return drflac_seek_to_pcm_frame(d, (drflac_uint64)p) != 0; }
    int64_t read(float* o, int64_t n) override { return (int64_t)drflac_read_pcm_frames_f32(d, (drflac_uint64)n, o); }
};
struct Mp3Decoder : Decoder {
    FILE* f = nullptr;
    drmp3 m{};
    bool ok = false;
    std::vector<drmp3_seek_point> pts;
    ~Mp3Decoder() override { if (ok) drmp3_uninit(&m); if (f) fclose(f); }
    static drmp3_bool32 sk(void* u, int o, drmp3_seek_origin w) { return seek64((FILE*)u, o, whence(w, DRMP3_SEEK_SET, DRMP3_SEEK_CUR)) == 0; }
    static drmp3_bool32 tl(void* u, drmp3_int64* c) { *c = tell64((FILE*)u); return *c >= 0; }
    bool init() {
        ok = drmp3_init(&m, cbRead, sk, tl, nullptr, f, nullptr) != 0;
        if (!ok) return false;
        rate = m.sampleRate; channels = (int)m.channels; frames = (int64_t)drmp3_get_pcm_frame_count(&m);
        drmp3_uint32 n = (drmp3_uint32)clamp<int64_t>(frames / (int64_t)rate / 5, 1, 4000);
        pts.resize(n);
        if (drmp3_calculate_seek_points(&m, &n, pts.data())) drmp3_bind_seek_table(&m, n, pts.data());
        return frames > 0;
    }
    bool seek(int64_t p) override { return drmp3_seek_to_pcm_frame(&m, (drmp3_uint64)p) != 0; }
    int64_t read(float* o, int64_t n) override { return (int64_t)drmp3_read_pcm_frames_f32(&m, (drmp3_uint64)n, o); }
};

template <class D> static std::unique_ptr<Decoder> tryOpen(const std::string& path) {
    auto d = std::make_unique<D>();
    d->f = openUtf8(path, "rb");
    if (!d->f || !d->init()) return nullptr;
    if (d->channels < 1 || d->channels > 64 || d->rate < 1000 || d->rate > 1000000) return nullptr;
    return d;
}

std::unique_ptr<Decoder> Decoder::open(const std::string& path, std::string& err) {
    FILE* f = openUtf8(path, "rb");
    if (!f) { err = "The file could not be opened: " + path; return nullptr; }
    unsigned char h[12] = {0};
    size_t n = fread(h, 1, 12, f);
    fclose(f);
    std::unique_ptr<Decoder> d;
    if (n == 12 && (!memcmp(h, "RIFF", 4) || !memcmp(h, "RF64", 4) || !memcmp(h, "RIFX", 4) || !memcmp(h, "riff", 4) || !memcmp(h, "FORM", 4)))
        d = tryOpen<WavDecoder>(path);
    else if (n == 12 && !memcmp(h, "fLaC", 4))
        d = tryOpen<FlacDecoder>(path);
    else if (n == 12 && (!memcmp(h, "ID3", 3) || (h[0] == 0xFF && (h[1] & 0xE0) == 0xE0)))
        d = tryOpen<Mp3Decoder>(path);
    if (!d) err = "The file is not a readable WAV, AIFF, FLAC or MP3 file: " + path;
    return d;
}

bool loadAudio(const std::string& path, std::vector<float>& out, int& channels, double& rate, std::string& err, int64_t maxFrames) {
    auto d = Decoder::open(path, err);
    if (!d) return false;
    channels = std::min(2, d->channels);
    rate = d->rate;
    out.clear();
    int64_t left = maxFrames;
    std::vector<float> b((size_t)(8192 * d->channels));
    while (left > 0) {
        int64_t n = d->read(b.data(), std::min<int64_t>(8192, left));
        if (n <= 0) break;
        for (int64_t i = 0; i < n; ++i)
            for (int c = 0; c < channels; ++c) out.push_back(b[(size_t)(i * d->channels + c)]);
        left -= n;
    }
    return true;
}

// ---- paged source --------------------------------------------------------

std::atomic<int64_t> AudioSource::totalBytes{0};

std::shared_ptr<AudioSource> AudioSource::open(const std::string& path, std::string& err) {
    auto d = Decoder::open(path, err);
    if (!d) return nullptr;
    std::shared_ptr<AudioSource> s(new AudioSource(path));
    s->rate = d->rate;
    s->channels = std::min(2, d->channels);
    s->frames = d->frames;
    size_t n = (size_t)((d->frames + kPage - 1) / kPage);
    s->pages_ = std::vector<std::atomic<float*>>(n);
    for (auto& p : s->pages_) p.store(nullptr);
    s->lastUse.assign(n, 0);
    s->dec_ = std::move(d);
    return s;
}
AudioSource::~AudioSource() { for (auto& p : pages_) freePage(p.load()); }
void AudioSource::freePage(float* p) {
    if (p) { delete[] p; totalBytes -= kPage * 2 * (int64_t)sizeof(float); }
}
float* AudioSource::unlinkPage(int64_t i) { return pages_[(size_t)i].exchange(nullptr, std::memory_order_seq_cst); }

bool AudioSource::loadPage(int64_t i) {
    std::lock_guard<std::mutex> g(mutex_);
    if (pages_[(size_t)i].load()) return true;
    float* p = new float[(size_t)kPage * 2]();
    totalBytes += kPage * 2 * (int64_t)sizeof(float);
    int64_t want = std::min(kPage, frames - i * kPage), got = 0;
    if (dec_->seek(i * kPage)) {
        tmp_.resize((size_t)(4096 * dec_->channels));
        while (got < want) {
            int64_t n = dec_->read(tmp_.data(), std::min<int64_t>(4096, want - got));
            if (n <= 0) break;
            for (int64_t k = 0; k < n; ++k)
                for (int c = 0; c < 2; ++c) {
                    float v = tmp_[(size_t)(k * dec_->channels + (c < channels ? c : 0))];
                    p[(got + k) * 2 + c] = std::isfinite(v) ? v : 0.0f;
                }
            got += n;
        }
    }
    // A damaged tail stays silent instead of being asked for again and again.
    pages_[(size_t)i].store(p, std::memory_order_seq_cst);
    return true;
}

bool AudioSource::fetch(int64_t a, int n, float* l, float* r, bool load) noexcept {
    bool ok = true;
    int i = 0;
    while (i < n) {
        int64_t p = a + i;
        if (p < 0) {
            int m = (int)std::min<int64_t>(n - i, -p);
            std::fill(l + i, l + i + m, 0.0f); std::fill(r + i, r + i + m, 0.0f);
            i += m;
            continue;
        }
        if (p >= frames) {
            std::fill(l + i, l + n, 0.0f); std::fill(r + i, r + n, 0.0f);
            break;
        }
        int64_t pg = p / kPage, o = p % kPage;
        int m = (int)std::min<int64_t>(std::min<int64_t>(n - i, kPage - o), frames - p);
        const float* d = page(pg);
        if (!d && load) { loadPage(pg); d = page(pg); }
        if (d) {
            d += o * 2;
            for (int k = 0; k < m; ++k) { l[i + k] = d[2 * k]; r[i + k] = d[2 * k + 1]; }
        } else {
            ok = false;
            std::fill(l + i, l + i + m, 0.0f); std::fill(r + i, r + i + m, 0.0f);
        }
        i += m;
    }
    return ok;
}

// ---- writers -------------------------------------------------------------

bool parseFormat(const std::string& s, FileFormat& f) {
    if (s == "wav16") f = FileFormat::Wav16;
    else if (s == "wav24") f = FileFormat::Wav24;
    else if (s == "wav32f") f = FileFormat::Wav32f;
    else if (s == "flac") f = FileFormat::Flac;
    else return false;
    return true;
}
const char* formatExtension(FileFormat f) { return f == FileFormat::Flac ? ".flac" : ".wav"; }

static inline void put16(uint8_t* p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static inline void put32(uint8_t* p, uint32_t v) { put16(p, v); put16(p + 2, v >> 16); }
static inline void put64(uint8_t* p, uint64_t v) { put32(p, (uint32_t)v); put32(p + 4, (uint32_t)(v >> 32)); }

struct Quantizer {
    bool dither;
    Rng rng;
    double full;
    int32_t lo, hi;
    Quantizer(int bits, bool d) : dither(d), full(std::ldexp(1.0, bits - 1)), lo(-(1 << (bits - 1))), hi((1 << (bits - 1)) - 1) {}
    inline int32_t operator()(float x) {
        double v = std::isfinite(x) ? (double)x * full : 0.0;
        if (dither) v += (double)rng.unipolar() - (double)rng.unipolar();
        v = std::floor(v + 0.5);
        return v < lo ? lo : (v > hi ? hi : (int32_t)v);
    }
};

struct WavWriter : AudioWriter {
    FILE* f;
    int rate, ch, bytes;
    bool flt;
    Quantizer q;
    uint64_t data = 0;
    bool bad = false;
    std::vector<uint8_t> b;
    WavWriter(FILE* f_, int r, int c, int bits, bool isFloat, bool d) : f(f_), rate(r), ch(c), bytes(bits / 8), flt(isFloat), q(isFloat ? 24 : bits, d) { header(); }
    ~WavWriter() override { close(); }
    // The JUNK chunk is exchanged for ds64 when a long render passes 4 GB.
    void header() {
        uint8_t h[104] = {0};
        bool big = data + 200 > 0xFFFFFFFFull;
        memcpy(h, big ? "RF64" : "RIFF", 4);
        put32(h + 4, big ? 0xFFFFFFFFu : (uint32_t)(data + (data & 1) + 96));
        memcpy(h + 8, "WAVE", 4);
        memcpy(h + 12, big ? "ds64" : "JUNK", 4);
        put32(h + 16, 28);
        if (big) { put64(h + 20, data + (data & 1) + 96); put64(h + 28, data); put64(h + 36, data / (uint64_t)(ch * bytes)); }
        memcpy(h + 48, "fmt ", 4);
        put32(h + 52, 40);
        put16(h + 56, 0xFFFE);
        put16(h + 58, (uint32_t)ch);
        put32(h + 60, (uint32_t)rate);
        put32(h + 64, (uint32_t)(rate * ch * bytes));
        put16(h + 68, (uint32_t)(ch * bytes));
        put16(h + 70, (uint32_t)(bytes * 8));
        put16(h + 72, 22);
        put16(h + 74, (uint32_t)(bytes * 8));
        put32(h + 76, ch == 1 ? 4 : 3);
        static const uint8_t guid[14] = {0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xAA, 0, 0x38, 0x9B, 0x71};
        put16(h + 80, flt ? 3 : 1);
        memcpy(h + 82, guid, 14);
        memcpy(h + 96, "data", 4);
        put32(h + 100, big ? 0xFFFFFFFFu : (uint32_t)data);
        bad |= fwrite(h, 1, sizeof h, f) != sizeof h;
    }
    bool write(const float* x, int64_t n) override {
        if (!f) return false;
        size_t c = (size_t)(n * ch);
        b.resize(c * (size_t)bytes);
        uint8_t* p = b.data();
        if (flt) memcpy(p, x, c * 4);
        else if (bytes == 2) for (size_t i = 0; i < c; ++i) put16(p + 2 * i, (uint32_t)q(x[i]));
        else for (size_t i = 0; i < c; ++i) { uint32_t v = (uint32_t)q(x[i]); p[3 * i] = (uint8_t)v; p[3 * i + 1] = (uint8_t)(v >> 8); p[3 * i + 2] = (uint8_t)(v >> 16); }
        bad |= fwrite(p, 1, b.size(), f) != b.size();
        data += b.size();
        return !bad;
    }
    bool close() override {
        if (!f) return !bad;
        if (data & 1) { uint8_t z = 0; bad |= fwrite(&z, 1, 1, f) != 1; }
        bad |= seek64(f, 0, SEEK_SET) != 0;
        header();
        bad |= fclose(f) != 0;
        f = nullptr;
        return !bad;
    }
};

// FLAC, 24 bit: Levinson-Durbin linear prediction, stereo decorrelation and
// partitioned Rice coding.
struct FlacWriter : AudioWriter {
    static constexpr int kBlock = 4096, kBits = 24, kMaxOrder = 8, kPrec = 14;
    FILE* f;
    int rate, ch;
    Quantizer q;
    bool bad = false;
    std::vector<int32_t> pend;       // interleaved
    std::vector<uint8_t> out;
    uint64_t acc = 0; int nacc = 0;
    uint64_t total = 0; uint32_t frameNo = 0;
    uint32_t minFrame = 0xFFFFFF, maxFrame = 0;
    // MD5 of the raw samples, required by strict decoders.
    uint32_t md[4] = {0x67452301, 0xefcdab89, 0x98badcfe, 0x10325476};
    uint32_t K[64];
    uint8_t mb[64]; size_t mn = 0; uint64_t mlen = 0;
    double window[kBlock];

    FlacWriter(FILE* f_, int r, int c, bool d) : f(f_), rate(r), ch(c), q(kBits, d) {
        for (int i = 0; i < 64; ++i) K[i] = (uint32_t)std::floor(std::fabs(std::sin(i + 1.0)) * 4294967296.0);
        for (int i = 0; i < kBlock; ++i) { double x = (i + 0.5) / kBlock * 2 - 1; window[i] = 1 - x * x * x * x; }
        header();
    }
    ~FlacWriter() override { close(); }
    void bits(uint64_t v, int n) {
        if (n > 32) { bits(v >> 32, n - 32); v &= 0xFFFFFFFFull; n = 32; }
        if (!n) return;
        acc = (acc << n) | (v & ((1ull << n) - 1));
        nacc += n;
        while (nacc >= 8) { nacc -= 8; out.push_back((uint8_t)(acc >> nacc)); }
    }
    void sbits(int64_t v, int n) { bits((uint64_t)v & ((1ull << n) - 1), n); }
    void align() { if (nacc) bits(0, 8 - nacc); }
    void header() {
        out.clear();
        for (char c : {'f', 'L', 'a', 'C'}) out.push_back((uint8_t)c);
        bits(0x80, 8); bits(34, 24);
        bits(kBlock, 16); bits(kBlock, 16);
        bits(maxFrame ? minFrame : 0, 24); bits(maxFrame, 24);
        bits((uint64_t)rate, 20); bits((uint64_t)(ch - 1), 3); bits(kBits - 1, 5); bits(total, 36);
        for (int i = 0; i < 4; ++i) for (int k = 0; k < 4; ++k) bits((md[i] >> (8 * k)) & 255, 8);
        bad |= fwrite(out.data(), 1, out.size(), f) != out.size();
        out.clear();
    }
    void md5block(const uint8_t* p) {
        static const uint8_t s[4][4] = {{7, 12, 17, 22}, {5, 9, 14, 20}, {4, 11, 16, 23}, {6, 10, 15, 21}};
        uint32_t m[16];
        for (int i = 0; i < 16; ++i) m[i] = p[4 * i] | (uint32_t)p[4 * i + 1] << 8 | (uint32_t)p[4 * i + 2] << 16 | (uint32_t)p[4 * i + 3] << 24;
        uint32_t a = md[0], b = md[1], c = md[2], d = md[3];
        for (int i = 0; i < 64; ++i) {
            uint32_t F; int g;
            if (i < 16) { F = (b & c) | (~b & d); g = i; }
            else if (i < 32) { F = (d & b) | (~d & c); g = (5 * i + 1) & 15; }
            else if (i < 48) { F = b ^ c ^ d; g = (3 * i + 5) & 15; }
            else { F = c ^ (b | ~d); g = (7 * i) & 15; }
            F += a + K[i] + m[g];
            a = d; d = c; c = b;
            int r = s[i / 16][i % 4];
            b += (F << r) | (F >> (32 - r));
        }
        md[0] += a; md[1] += b; md[2] += c; md[3] += d;
    }
    void md5(uint8_t v) { mb[mn++] = v; ++mlen; if (mn == 64) { md5block(mb); mn = 0; } }
    void md5end() {
        uint64_t n = mlen * 8;
        md5(0x80);
        while (mn != 56) md5(0);
        for (int i = 0; i < 8; ++i) md5((uint8_t)(n >> (8 * i)));
    }

    // type: 0 constant, 1 verbatim, 2 linear prediction, 3 fixed predictor
    struct Sub { int type = 1, order = 0, shift = 0, porder = 0; int32_t coef[kMaxOrder]; std::vector<int32_t> res; std::vector<int> k; uint64_t cost = 0; };
    static inline uint64_t zig(int64_t v) { return (uint64_t)(v < 0 ? -2 * v - 1 : 2 * v); }
    static uint64_t riceCost(const std::vector<int32_t>& r, int n, int order, int po, std::vector<int>& ks) {
        int parts = 1 << po, size = n >> po;
        ks.assign((size_t)parts, 0);
        uint64_t total = 0;
        size_t i = 0;
        for (int p = 0; p < parts; ++p) {
            int cnt = size - (p ? 0 : order);
            uint64_t sum = 0;
            size_t start = i;
            for (int j = 0; j < cnt; ++j, ++i) sum += zig(r[i]);
            int k = 0;
            while (k < 30 && ((uint64_t)cnt << (k + 1)) < sum) ++k;
            uint64_t best = ~0ull;
            for (int t = std::max(0, k - 1); t <= std::min(30, k + 1); ++t) {
                uint64_t c = 5 + (uint64_t)cnt * (uint64_t)(t + 1);
                for (size_t j = start; j < i; ++j) c += zig(r[j]) >> t;
                if (c < best) { best = c; ks[(size_t)p] = t; }
            }
            total += best;
        }
        return total;
    }
    void finish(Sub& s, int n, int bps) {
        uint64_t best = ~0ull;
        std::vector<int> ks;
        for (int po = 0; po <= 5; ++po) {
            if ((n >> po) << po != n || (n >> po) <= s.order) break;
            uint64_t c = riceCost(s.res, n, s.order, po, ks);
            if (c < best) { best = c; s.porder = po; s.k = ks; }
        }
        s.cost = best + (uint64_t)(s.order * bps) + 40 + (s.type == 2 ? (uint64_t)(s.order * kPrec) : 0);
    }
    Sub analyse(const std::vector<int32_t>& x, int n, int bps) {
        Sub v;
        v.cost = (uint64_t)n * (uint64_t)bps;
        bool same = true;
        for (int i = 1; i < n && same; ++i) same = x[(size_t)i] == x[0];
        if (same) { v.type = 0; v.cost = (uint64_t)bps; return v; }
        if (n > 32) {
            Sub s;
            s.type = 3; s.order = 2;
            s.res.resize((size_t)n - 2);
            for (int i = 2; i < n; ++i) s.res[(size_t)i - 2] = x[(size_t)i] - 2 * x[(size_t)i - 1] + x[(size_t)i - 2];
            finish(s, n, bps);
            if (s.cost < v.cost) v = s;
        }
        if (n == kBlock) {
            double w[kBlock], ac[kMaxOrder + 1];
            for (int i = 0; i < n; ++i) w[i] = x[(size_t)i] * window[i];
            for (int l = 0; l <= kMaxOrder; ++l) { double t = 0; for (int i = l; i < n; ++i) t += w[i] * w[i - l]; ac[l] = t; }
            double a[kMaxOrder] = {0}, e = ac[0] * (1 + 1e-9) + 1e-9;
            for (int i = 0; i < kMaxOrder; ++i) {
                double r = ac[i + 1];
                for (int j = 0; j < i; ++j) r -= a[j] * ac[i - j];
                r /= e;
                double t[kMaxOrder];
                memcpy(t, a, sizeof t);
                for (int j = 0; j < i; ++j) a[j] = t[j] - r * t[i - 1 - j];
                a[i] = r;
                e *= 1 - r * r;
            }
            double mx = 0;
            for (double c : a) mx = std::max(mx, std::fabs(c));
            int shift = std::min(14, (int)std::floor(std::log2(((1 << (kPrec - 1)) - 1) / std::max(mx, 1e-6))));
            if (shift >= 0 && std::isfinite(mx)) {
                Sub s;
                s.type = 2; s.order = kMaxOrder; s.shift = shift;
                for (int i = 0; i < kMaxOrder; ++i) s.coef[i] = clamp((int32_t)std::lround(a[i] * (1 << shift)), -(1 << (kPrec - 1)), (1 << (kPrec - 1)) - 1);
                s.res.resize((size_t)(n - kMaxOrder));
                bool fits = true;
                for (int i = kMaxOrder; i < n; ++i) {
                    int64_t p = 0;
                    for (int j = 0; j < kMaxOrder; ++j) p += (int64_t)s.coef[j] * x[(size_t)(i - 1 - j)];
                    int64_t d = (int64_t)x[(size_t)i] - (p >> shift);
                    if (d > 0x3FFFFFFF || d < -0x3FFFFFFF) { fits = false; break; }
                    s.res[(size_t)(i - kMaxOrder)] = (int32_t)d;
                }
                if (fits) { finish(s, n, bps); if (s.cost < v.cost) v = s; }
            }
        }
        return v;
    }
    void emit(const Sub& s, const std::vector<int32_t>& x, int n, int bps) {
        bits(0, 1);
        bits(s.type == 0 ? 0u : s.type == 1 ? 1u : s.type == 3 ? 8u + (unsigned)s.order : 32u + (unsigned)s.order - 1, 6);
        bits(0, 1);
        if (s.type == 0) { sbits(x[0], bps); return; }
        if (s.type == 1) { for (int i = 0; i < n; ++i) sbits(x[(size_t)i], bps); return; }
        for (int i = 0; i < s.order; ++i) sbits(x[(size_t)i], bps);
        if (s.type == 2) {
            bits(kPrec - 1, 4); sbits(s.shift, 5);
            for (int i = 0; i < s.order; ++i) sbits(s.coef[i], kPrec);
        }
        bits(1, 2); bits((uint64_t)s.porder, 4);
        size_t i = 0;
        for (int p = 0; p < 1 << s.porder; ++p) {
            int k = s.k[(size_t)p];
            bits((uint64_t)k, 5);
            for (int c = (n >> s.porder) - (p ? 0 : s.order); c > 0; --c, ++i) {
                uint64_t u = zig(s.res[i]), hi = u >> k;
                while (hi >= 31) { bits(0, 31); hi -= 31; }
                bits(1, (int)hi + 1);
                bits(u & ((1ull << k) - 1), k);
            }
        }
    }
    void block(const int32_t* x, int n) {
        std::vector<int32_t> c[4];
        for (auto& v : c) v.resize((size_t)n);
        for (int i = 0; i < n; ++i) for (int k = 0; k < ch; ++k) c[k][(size_t)i] = x[i * ch + k];
        int mode = ch - 1, a = 0, b = 1;
        const int bps[4] = {kBits, kBits, kBits, kBits + 1};      // left, right, mid, side
        Sub s[4];
        for (int k = 0; k < ch; ++k) s[k] = analyse(c[k], n, kBits);
        if (ch == 2) {
            for (int i = 0; i < n; ++i) { c[2][(size_t)i] = (c[0][(size_t)i] + c[1][(size_t)i]) >> 1; c[3][(size_t)i] = c[0][(size_t)i] - c[1][(size_t)i]; }
            s[2] = analyse(c[2], n, kBits);
            s[3] = analyse(c[3], n, kBits + 1);
            uint64_t best = s[0].cost + s[1].cost;
            auto alt = [&](int p, int r, int m) { uint64_t t = s[p].cost + s[r].cost; if (t < best) { best = t; a = p; b = r; mode = m; } };
            alt(0, 3, 8); alt(3, 1, 9); alt(2, 3, 10);
        }
        out.clear(); acc = 0; nacc = 0;
        bits(0x3FFE, 14); bits(0, 2);
        bits(7, 4); bits(0, 4);                              // block size follows in 16 bits, rate from the header
        bits((uint64_t)mode, 4); bits(6, 3); bits(0, 1);     // 24 bit
        uint32_t fn = frameNo++;
        if (fn < 0x80) bits(fn, 8);
        else {
            int len = fn < 0x800 ? 2 : fn < 0x10000 ? 3 : fn < 0x200000 ? 4 : fn < 0x4000000 ? 5 : 6;
            bits(((0xFFu << (8 - len)) & 0xFF) | (fn >> (6 * (len - 1))), 8);
            for (int i = len - 2; i >= 0; --i) bits(0x80 | ((fn >> (6 * i)) & 63), 8);
        }
        bits((uint64_t)(n - 1), 16);
        uint8_t c8 = 0;
        for (uint8_t v : out) { c8 ^= v; for (int i = 0; i < 8; ++i) c8 = (uint8_t)(c8 & 0x80 ? (c8 << 1) ^ 7 : c8 << 1); }
        bits(c8, 8);
        emit(s[a], c[a], n, bps[a]);
        if (ch == 2) emit(s[b], c[b], n, bps[b]);
        align();
        uint16_t c16 = 0;
        for (uint8_t v : out) { c16 ^= (uint16_t)(v << 8); for (int i = 0; i < 8; ++i) c16 = (uint16_t)(c16 & 0x8000 ? (c16 << 1) ^ 0x8005 : c16 << 1); }
        bits(c16, 16);
        minFrame = std::min(minFrame, (uint32_t)out.size());
        maxFrame = std::max(maxFrame, (uint32_t)out.size());
        bad |= fwrite(out.data(), 1, out.size(), f) != out.size();
        total += (uint64_t)n;
    }
    bool write(const float* x, int64_t n) override {
        if (!f) return false;
        for (int64_t i = 0; i < n * ch; ++i) {
            int32_t v = q(x[i]);
            pend.push_back(v);
            md5((uint8_t)v); md5((uint8_t)(v >> 8)); md5((uint8_t)(v >> 16));
        }
        size_t done = 0, sz = (size_t)(kBlock * ch);
        while (pend.size() - done >= sz) { block(pend.data() + done, kBlock); done += sz; }
        pend.erase(pend.begin(), pend.begin() + (long)done);
        return !bad;
    }
    bool close() override {
        if (!f) return !bad;
        if (!pend.empty()) block(pend.data(), (int)(pend.size() / (size_t)ch));
        md5end();
        bad |= seek64(f, 0, SEEK_SET) != 0;
        acc = 0; nacc = 0;
        header();
        bad |= fclose(f) != 0;
        f = nullptr;
        return !bad;
    }
};

std::unique_ptr<AudioWriter> AudioWriter::create(const std::string& path, FileFormat fmt, int rate, int ch, bool dither, std::string& err) {
    if (ch < 1 || ch > 2) { err = "Only mono and stereo files can be written."; return nullptr; }
    FILE* f = openUtf8(path, "wb");
    if (!f) { err = "The file could not be created: " + path; return nullptr; }
    setvbuf(f, nullptr, _IOFBF, 1 << 18);
    if (fmt == FileFormat::Flac) return std::make_unique<FlacWriter>(f, rate, ch, dither);
    int bits = fmt == FileFormat::Wav16 ? 16 : fmt == FileFormat::Wav24 ? 24 : 32;
    return std::make_unique<WavWriter>(f, rate, ch, bits, bits == 32, dither && bits != 32);
}

}  // namespace mq
