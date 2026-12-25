// Reading (wav, aiff, flac, mp3), paged streaming, and writing (wav, flac).
#pragma once
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace mq {

FILE* openUtf8(const std::string& path, const char* mode);
bool removeUtf8(const std::string& path);
bool renameUtf8(const std::string& from, const std::string& to);  // replaces an existing target
bool makeDirsUtf8(const std::string& dir);
std::string tempDirUtf8();
std::string programDirUtf8();                                     // without a final slash
int64_t fileSizeUtf8(const std::string& path);                    // -1 when it cannot be read

class Decoder {
public:
    virtual ~Decoder() = default;
    double rate = 0;
    int channels = 0;
    int64_t frames = 0;
    virtual bool seek(int64_t frame) = 0;
    virtual int64_t read(float* interleaved, int64_t frames) = 0;
    static std::unique_ptr<Decoder> open(const std::string& path, std::string& err);
};
// Whole file, at most two channels, interleaved.
bool loadAudio(const std::string& path, std::vector<float>& out, int& channels, double& rate, std::string& err, int64_t maxFrames = INT64_MAX);

// A file cut into pages that a background thread loads and drops while the
// audio thread reads whatever is there.
class AudioSource {
public:
    static constexpr int64_t kPage = 32768;
    static std::shared_ptr<AudioSource> open(const std::string& path, std::string& err);
    ~AudioSource();
    const std::string path;
    double rate = 0;
    int channels = 0;    // 1 or 2 (further channels are ignored)
    int64_t frames = 0;

    int64_t pageCount() const { return (int64_t)pages_.size(); }
    const float* page(int64_t i) const noexcept { return pages_[(size_t)i].load(std::memory_order_seq_cst); }
    bool loadPage(int64_t i);             // any thread but audio
    float* unlinkPage(int64_t i);         // the caller frees it with freePage after a grace period
    static void freePage(float* p);
    std::vector<uint64_t> lastUse;        // owned by the prefetch thread
    // Copies [a, a+n) into l and r; silence outside the file. False when a
    // page was missing.
    bool fetch(int64_t a, int n, float* l, float* r, bool load) noexcept;
    static std::atomic<int64_t> totalBytes;

private:
    explicit AudioSource(const std::string& p) : path(p) {}
    std::vector<std::atomic<float*>> pages_;
    std::mutex mutex_;
    std::unique_ptr<Decoder> dec_;
    std::vector<float> tmp_;
};

enum class FileFormat { Wav16, Wav24, Wav32f, Flac };
bool parseFormat(const std::string& s, FileFormat& f);
const char* formatExtension(FileFormat f);

class AudioWriter {
public:
    virtual ~AudioWriter() = default;
    // Interleaved floats. With dither, TPDF noise is added before rounding.
    virtual bool write(const float* interleaved, int64_t frames) = 0;
    virtual bool close() = 0;
    static std::unique_ptr<AudioWriter> create(const std::string& path, FileFormat fmt, int rate, int channels, bool dither, std::string& err);
};

}  // namespace mq
