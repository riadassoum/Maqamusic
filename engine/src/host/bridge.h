// Shared memory between the engine and a bridge. The two sides may differ in
// bitness, so only fixed-size types and no pointers.
#pragma once
#include <atomic>
#include <cstdint>
#include "host/plugin.h"

namespace mq::host {

constexpr uint32_t kSlots = 32, kMaxNotes = 512, kMaxParams = 1024, kMaxCcs = 512, kMaxBlock = 4096;
constexpr uint32_t kBridgeMagic = 0x4D514234;

struct Slot {
    int32_t frames, notes, params, ccs, inCh;
    uint32_t reset, hasTransport, pad;
    TransportInfo transport;
    NoteEvent note[kMaxNotes];
    ParamEvent param[kMaxParams];
    CcEvent cc[kMaxCcs];
    float in[4][kMaxBlock];
    float out[2][kMaxBlock];
};
struct Shared {
    uint32_t magic, size;
    std::atomic<uint32_t> posted, done;  // running counts; slot = count % kSlots
    Slot slot[kSlots];
};
static_assert(sizeof(NoteEvent) == 28 && sizeof(ParamEvent) == 16 && sizeof(CcEvent) == 12 && sizeof(TransportInfo) == 72, "same layout for 32 and 64 bit");
static_assert(std::atomic<uint32_t>::is_always_lock_free, "atomics must work across processes");

}  // namespace mq::host
