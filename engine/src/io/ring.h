// A short cut for live notes: a piece of memory shared with the add-on. The
// pipe needs a second thread in the add-on, which first has to be scheduled
// and to get Python's lock; writing here costs the key hook a few microseconds
// and can never make it wait.
//
// Layout: head (8 bytes, written by the add-on) at 0, tail (8, ours) at 64,
// capacity (8, a power of two) at 128, then from 256 the bytes: each message is
// a 32-bit length and one JSON text, wrapping around at the end.
#pragma once
#include <atomic>
#include <cstdint>
#include <cstring>
#include <functional>
#include <string>
#include <thread>
#ifdef _WIN32
#include <windows.h>
#include <avrt.h>
#else
#include <chrono>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>
#endif

namespace mq {

class NoteRing {
public:
    ~NoteRing() { close(); }
    bool open(const std::string& name, size_t capacity, std::function<void(std::string&)> take, std::string& err) {
        close();
        if (capacity < 1024 || capacity > (1u << 24) || (capacity & (capacity - 1))) { err = "The shared memory has a wrong size."; return false; }
        size_ = capacity + 256;
#ifdef _WIN32
        std::wstring w(name.begin(), name.end());        // made of plain letters by the add-on
        map_ = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, w.c_str());
        if (map_) mem_ = (char*)MapViewOfFile(map_, FILE_MAP_ALL_ACCESS, 0, 0, size_);
        event_ = OpenEventW(SYNCHRONIZE | EVENT_MODIFY_STATE, FALSE, (w + L"-event").c_str());
        if (!mem_ || !event_) { err = "The shared memory could not be opened."; close(); return false; }
#else
        int fd = ::open(name.c_str(), O_RDWR);
        if (fd >= 0) {
            void* p = mmap(nullptr, size_, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
            ::close(fd);
            if (p != MAP_FAILED) mem_ = (char*)p;
        }
        if (!mem_) { err = "The shared memory could not be opened."; return false; }
#endif
        cap_ = capacity;
        quit_ = false;
        th_ = std::thread([this, take = std::move(take)] { run(take); });
        return true;
    }
    void close() {
        if (th_.joinable()) {
            quit_ = true;
#ifdef _WIN32
            SetEvent(event_);
#endif
            th_.join();
        }
#ifdef _WIN32
        if (mem_) UnmapViewOfFile(mem_);
        if (map_) CloseHandle(map_);
        if (event_) CloseHandle(event_);
        map_ = event_ = nullptr;
#else
        if (mem_) munmap(mem_, size_);
#endif
        mem_ = nullptr;
    }

private:
    std::atomic<uint64_t>& word(size_t at) { return *reinterpret_cast<std::atomic<uint64_t>*>(mem_ + at); }
    void copy(uint64_t from, char* to, size_t n) {
        for (size_t i = 0; i < n;) {
            size_t p = (size_t)((from + i) & (cap_ - 1)), m = std::min(n - i, cap_ - p);
            memcpy(to + i, mem_ + 256 + p, m);
            i += m;
        }
    }
    void run(const std::function<void(std::string&)>& take) {
#ifdef _WIN32
        // Awake for microseconds at a time, but then at once.
        DWORD task = 0;
        HANDLE mm = AvSetMmThreadCharacteristicsW(L"Pro Audio", &task);
        struct Back { HANDLE h; ~Back() { if (h) AvRevertMmThreadCharacteristics(h); } } back{mm};
        if (!mm) SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
#endif
        uint64_t tail = word(64).load();
        std::string s;
        while (!quit_) {
            uint64_t head = word(0).load(std::memory_order_acquire);
            if (head == tail) {
#ifdef _WIN32
                WaitForSingleObject(event_, 500);
#else
                std::this_thread::sleep_for(std::chrono::microseconds(200));
#endif
                continue;
            }
            uint32_t n = 0;
            if (head - tail > cap_ || head - tail < 4) { tail = head; word(64).store(tail, std::memory_order_release); continue; }
            copy(tail, (char*)&n, 4);
            if (n > head - tail - 4) { tail = head; word(64).store(tail, std::memory_order_release); continue; }   // damaged: start afresh
            s.resize(n);
            copy(tail + 4, &s[0], n);
            tail += 4 + n;
            word(64).store(tail, std::memory_order_release);
            take(s);
        }
    }
    char* mem_ = nullptr;
    size_t cap_ = 0, size_ = 0;
    std::atomic<bool> quit_{false};
    std::thread th_;
#ifdef _WIN32
    HANDLE map_ = nullptr, event_ = nullptr;
#endif
};

}  // namespace mq
