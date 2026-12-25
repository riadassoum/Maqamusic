// The VST 2 header we vendor leaves a few things unnamed or, for 32-bit, typed
// wrongly; this file adds only what the host and the test plug-in need.
#pragma once
#if !defined(_WIN32) && !defined(__cdecl)
#define __cdecl
#endif
#include "vst.h"

namespace mq::vst2 {

// The vendored callback type has a 64-bit fourth argument, which shifts the
// rest of the stack in a 32-bit process. The argument is pointer sized.
using HostCallback = intptr_t(__cdecl*)(vst_effect_t*, int32_t op, int32_t index, intptr_t value, void* ptr, float opt);
using EntryPoint = vst_effect_t*(__cdecl*)(HostCallback);

enum { kHostGetTime = 0x07 };
enum { kPlugProgramNameIndexed = 0x1D };

// The reserved field is pointer sized, so the table starts at 16 in a 64-bit
// process; the vendored struct has it at 8 and holds one pointer to a table.
struct EventList {
    int32_t count;
    intptr_t reserved;
    vst_event_t* events[1];  // count of them
};

struct TimeInfo {
    double samplePos, sampleRate, nanoSeconds, ppqPos, tempo, barStartPos, cycleStartPos, cycleEndPos;
    int32_t timeSigNumerator, timeSigDenominator, smpteOffset, smpteFrameRate, samplesToNextClock, flags;
};
enum : int32_t {
    kTransportChanged = 1, kTransportPlaying = 1 << 1, kTransportCycle = 1 << 2, kTransportRecording = 1 << 3,
    kNanosValid = 1 << 8, kPpqValid = 1 << 9, kTempoValid = 1 << 10, kBarsValid = 1 << 11, kCycleValid = 1 << 12, kTimeSigValid = 1 << 13,
};

}  // namespace mq::vst2
