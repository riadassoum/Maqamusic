// A tiny VST2 plug-in used only by the tests. It writes every MIDI event it
// receives to the file named by MQTEST_LOG, and can be told to misbehave:
// noise on standard output, a slow load (MQTEST_SLOW, milliseconds), a hang
// (parameter 1) and a crash (parameter 2).
//
//   i686-w64-mingw32-g++ -O2 -shared -static -Iengine/third_party/vst2/include
//       tests/fixtures_src/vst2probe.cpp -o probe.dll
// Add -DPROBE_EFFECT for the effect version.
#include <windows.h>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cmath>
#include <vst.h>

static float g_params[3] = {0.25f, 0.0f, 0.0f};
static int g_program = 0;
static char g_chunk[64];
static float g_phase = 0, g_level = 0;
static vst_effect_t g_fx;

static void logline(const char* fmt, ...) {
    const char* path = getenv("MQTEST_LOG");
    if (!path) return;
    FILE* f = fopen(path, "a");
    if (!f) return;
    va_list a; va_start(a, fmt); vfprintf(f, fmt, a); va_end(a);
    fputc('\n', f); fclose(f);
}

static void noise(const char* s) {
    printf("%s\n", s); fflush(stdout);
    DWORD n; HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE);
    if (h) WriteFile(h, s, (DWORD)strlen(s), &n, NULL);
}

static intptr_t __cdecl control(vst_effect_t*, int32_t op, int32_t i, intptr_t v, void* p, float) {
    char* s = (char*)p;
    switch (op) {
    case 0x00: logline("open thread=%lu", GetCurrentThreadId()); return 0;
    case 0x01: logline("close"); return 0;
    case 0x02: g_program = (int)v; g_params[0] = 0.1f * (g_program + 1); logline("program %d", g_program); return 0;
    case 0x03: return g_program;
    case 0x05: snprintf(s, 24, "Preset %d", g_program + 1); return 1;
    case 0x06: strcpy(s, "x"); return 1;
    case 0x07: snprintf(s, 8, "%.2f", g_params[i]); return 1;
    case 0x08: strcpy(s, i == 0 ? "Level" : i == 1 ? "Hang" : "Crash"); return 1;
    case 0x17: snprintf(g_chunk, sizeof g_chunk, "PROBE %.4f", g_params[0]); *(char**)p = g_chunk; return (intptr_t)strlen(g_chunk) + 1;
    case 0x18: if (!strncmp(s, "PROBE ", 6)) g_params[0] = (float)atof(s + 6); return 1;
    case 0x19: {
        // the event list is a count, a pointer-sized reserve, then pointers
        int32_t count = *(int32_t*)p;
        unsigned char** ev = (unsigned char**)((char*)p + 2 * sizeof(intptr_t));
        for (int k = 0; k < count; ++k) {
            const unsigned char* d = ev[k] + 24;
            if (*(int32_t*)ev[k] != 1) continue;
            logline("midi %02x %02x %02x thread=%lu", d[0], d[1], d[2], GetCurrentThreadId());
            if ((d[0] & 0xf0) == 0x90 && d[2]) g_level = 0.2f;
            else if ((d[0] & 0xf0) == 0x80 || (d[0] & 0xf0) == 0x90) g_level = 0;
        }
        return 1;
    }
    case 0x1D: if (s) snprintf(s, 24, "Preset %d", i + 1); return i < 3;
#ifdef PROBE_EFFECT
    case 0x23: return 1;
    case 0x2D: strcpy(s, "Probe Effect"); return 1;
#else
    case 0x23: return 2;
    case 0x2D: strcpy(s, "Probe Synth"); return 1;
#endif
    case 0x2F: strcpy(s, "Maqamusic tests"); return 1;
    case 0x30: strcpy(s, "Probe"); return 1;
    case 0x33: return s && (!strcmp(s, "receiveVstEvents") || !strcmp(s, "receiveVstMidiEvent"));
    case 0x3A: return 2400;
    }
    return 0;
}

static void __cdecl setp(vst_effect_t*, uint32_t i, float v) {
    if (i == 1 && v > 0.9f) Sleep(60000);
    if (i == 2 && v > 0.9f) TerminateProcess(GetCurrentProcess(), 3);
    if (i < 3) g_params[i] = v;
}
static float __cdecl getp(vst_effect_t*, uint32_t i) { return i < 3 ? g_params[i] : 0; }

static void __cdecl process(vst_effect_t*, const float* const* in, float** out, int32_t n) {
    for (int k = 0; k < n; ++k) {
#ifdef PROBE_EFFECT
        out[0][k] = in[0][k] * g_params[0]; out[1][k] = in[1][k] * g_params[0];
#else
        (void)in;
        g_phase += 0.03f;
        out[0][k] = out[1][k] = g_level * g_params[0] * sinf(g_phase);
#endif
    }
}

extern "C" __declspec(dllexport) vst_effect_t* VSTPluginMain(vst_host_callback_t) {
    noise("{\"ok\": false, \"noise\": \"probe plug-in says hello\"}");
    if (const char* ms = getenv("MQTEST_SLOW")) Sleep(atoi(ms));
    memset(&g_fx, 0, sizeof g_fx);
    g_fx.magic_number = 0x56737450;
    g_fx.control = control;
    g_fx.process = process;
    g_fx.set_parameter = setp;
    g_fx.get_parameter = getp;
    g_fx.num_programs = 3;
    g_fx.num_params = 3;
    g_fx.num_outputs = 2;
    g_fx.process_float = process;
#ifdef PROBE_EFFECT
    g_fx.num_inputs = 2;
    g_fx.unique_id = 0x4d515031;
    g_fx.flags = (1 << 5) | (1 << 4);
#else
    g_fx.unique_id = 0x4d515032;
    g_fx.flags = (1 << 5) | (1 << 4) | (1 << 8);
#endif
    return &g_fx;
}
