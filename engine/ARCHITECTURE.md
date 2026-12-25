# Maqamusic 4.0 architecture

Read this before touching the engine, the host or the studio. It is the contract between them.

## Goals, in order
1. Never harm the screen reader. No third-party plug-in code, no audio callback and no blocking wait ever runs inside NVDA.
2. Exact quarter tones everywhere: live play, sequenced playback, render, every plug-in format.
3. A real multitrack studio, usable entirely by speech and keyboard.
4. Everything that worked in 3.9.3 still works, including when the engine is missing or dead.

## Processes
    nvda.exe (Python)  --JSON lines over pipes-->  maqamengine.exe (x64)  --shared memory-->  maqamengine32.exe --bridge
                                                                          \-shared memory-->  maqamengine.exe   --bridge (isolated 64-bit plug-ins)

* `maqamengine.exe`: C++17, statically linked, no runtime to install. Built from `engine/` with CMake + Ninja, by mingw-w64 (shipping) and by native Linux g++ (tests, null audio device).
* `maqamengine32.exe`: the same sources built for x86. Hosts 32-bit plug-ins only.
* Shipped in `globalPlugins/maqamKeyboard/engine/`. The BASS host (`nativehost.py`, `native*/`, `python32/`) stays as a selectable fallback for VST2.
* The engine exits by itself when stdin closes, so it never outlives NVDA. Bridges exit when their parent dies.

## Source layout (engine/)
    src/core/      graph, transport, tempo map, sequencer, clips, automation, latency compensation, mixer, render, project state
    src/dsp/       built-in instruments and effects
    src/io/        audio device (miniaudio), file reading and writing
    src/host/      plug-in formats, scanner, bridge, editor windows
    src/rpc/       JSON protocol, command table, main()
    tests/         C++ tests; tests/plugins/ small VST3, CLAP and VST2 test plug-ins built by us
    third_party/   vendored, permissive licences only, never edited

## The plug-in interface (src/host/plugin.h) — the seam between core and host
```cpp
namespace mq {
struct NoteEvent { int32_t frame; enum Type:uint8_t{On,Off,Choke,Tune} type; int32_t voiceId; int16_t key; float velocity; float cents; int16_t channel; };
struct ParamEvent { int32_t frame; uint32_t index; double value; };         // value normalised 0..1
struct CcEvent { int32_t frame; int16_t channel; int16_t cc; float value; }; // cc 128 = channel pressure, 129 = pitch wheel (-1..1)
struct TransportInfo { double sampleRate, bpm, ppqPos, barStartPpq, loopStartPpq, loopEndPpq; int64_t samplePos; int numerator, denominator; bool playing, recording, looping; };
struct ProcessData { int frames; const float* const* in; float* const* out; int inCh, outCh;
  const NoteEvent* notes; int noteCount; const ParamEvent* params; int paramCount; const CcEvent* ccs; int ccCount; const TransportInfo* transport; };
struct ParamInfo { uint32_t index; std::string id, name, unit, group; double def; int steps; bool automatable, readOnly, hidden, bypass; };
struct PluginDesc { std::string format, path, uid, name, vendor, version, category; bool instrument, effect; int bits; };
class IPlugin { public: virtual ~IPlugin() = default;
  virtual const PluginDesc& desc() const = 0;
  virtual bool prepare(double sampleRate, int maxFrames, std::string& err) = 0;   // main thread
  virtual void release() = 0;
  virtual void process(const ProcessData&) noexcept = 0;                          // audio thread: no locks, no allocation
  virtual void reset() = 0;                                                       // silence every voice
  virtual int latency() const = 0;  virtual double tailSeconds() const = 0;
  virtual std::vector<ParamInfo> params() = 0;
  virtual double getParam(uint32_t) = 0;  virtual void setParam(uint32_t, double) = 0; // main thread
  virtual std::string paramText(uint32_t, double) = 0;  virtual bool textToParam(uint32_t, const std::string&, double&) = 0;
  virtual std::vector<std::string> presets() = 0; virtual int currentPreset() = 0; virtual bool loadPreset(int) = 0;
  virtual bool saveState(std::vector<uint8_t>&) = 0; virtual bool loadState(const uint8_t*, size_t) = 0;
  virtual bool hasEditor() = 0; virtual bool openEditor(const std::string& title) = 0; virtual void closeEditor() = 0;
  virtual bool alive() const = 0; virtual std::string microtuning() const = 0;    // "per-note", "pitch-bend", "none"
};
std::unique_ptr<IPlugin> createPlugin(const PluginDesc&, bool isolated, std::string& err); // host team
std::unique_ptr<IPlugin> createBuiltin(const std::string& uid, std::string& err);          // core team, format "builtin"
}
```
`core/` depends only on `host/plugin.h`. Per-note tuning belongs to the host: each plug-in gets exactly ONE mechanism, because one that honoured two would double the detune. VST3: note expression tuning if offered, else one channel per voice with IMidiMapping pitch bend, else NoteOn tuning. CLAP: note-expression tuning when the note port speaks the CLAP dialect. VST2: one channel per voice with bend. A plug-in whose bend moves every note is first switched to MPE (`mpe`), and if it does not know that, played on one instance per pitch offset in use (`copies`: 2 at first, up to 6, within limits of memory and CPU); `mono` is one instance, exact for one offset at a time. That order is only the starting guess: on first load the route is checked by measuring a rendered test note off-line, corrected if another route measures right, cached with the scan result, and can be overridden with `fx.tuning`. A plug-in whose test note cannot be measured (silent, percussive, noisy) keeps the starting guess and is reported as unverified; if no route works, `microtuning()` is "none" and the user is told. A voice's tuning must be in force before its note-on, and never change a voice that is still ringing.

## Threads in the engine
* RPC thread reads stdin. Main thread owns the graph, all plug-in main-thread calls and (Windows) the message pump. Audio thread only processes.
* Main to audio: an immutable compiled snapshot swapped by atomic pointer, plus lock-free single-producer queues for live events. Old snapshots are freed on the main thread. The audio thread never locks, allocates, frees, logs or touches files. Denormals are flushed. Audio clips stream through a prefetch thread.
* stdout is written by one writer thread only; logs go to stderr or `--log FILE`.

## Protocol 1
One UTF-8 JSON object per line, both ways.
Request `{"id":7,"m":"track.put","p":{...}}` -> `{"id":7,"ok":true,"r":{...}}` or `{"id":7,"ok":false,"e":"human sentence","code":"short_code"}`. No `id` means fire and forget (live notes). Requests answer in order, except `live.*`, which overtake whatever waits, and those marked async, which answer `{"job":n}` at once and finish with an event. Events: `{"ev":"name", ...}`.
Musical positions are quarter notes ("beats") as floats. Levels are dB; -inf is -150. Pan -1..1. Ids are strings chosen by the client.

| Method | Parameters | Result |
|---|---|---|
| engine.hello | client, protocol | version, source (mark of the sources it was built from, see tools/engine_source.py), protocol, bits, os, formats[] |
| engine.quit | | |
| device.list | | types:[{type,outputs:[{id,name,default}],inputs:[..]}] |
| device.open | type?, output?, input?, rate?, block?, exclusive? | rate, block, latencyMs, name |
| device.close / device.status | | open, rate, block, latencyMs, cpu, xruns |
| plugin.scan (async) | paths[]?, rescan? | ev scan.progress {path,done,total}; ev scan.done {plugins:[PluginDesc],failed:[{path,reason}]} |
| plugin.builtins | | [PluginDesc] |
| project.reset | | |
| project.set | tempo:[{beat,bpm}], meter:[{beat,num,den}], loop:{on,start,end}, metronome:{on,volume,accents[]}, a4 | |
| track.put | track (below); creates or fully replaces everything except its fx instances | warnings[] |
| track.remove / track.order | id / ids[] | |
| track.level | id, vol?, pan?, width?, mute?, solo?, arm? | cheap, smoothed, no snapshot rebuild |
| fx.add | track, index, desc or {format,path,uid}, state?, isolated?, fx (id) | name, latency, params(count), hasEditor, microtuning |
| fx.remove / fx.move / fx.bypass | fx, index / on | |
| fx.params | fx, from?, count?, find? | params:[ParamInfo + value,text] |
| fx.param | fx, index, value or text | value, text |
| fx.tuning | fx, route? (auto, expression, noteon, bend, mpe, copies, mono, none) | route, verified |
| fx.presets / fx.preset | fx / fx, index | |
| fx.state | fx, data? (base64; get when absent) | data |
| fx.editor | fx, open | |
| transport.play / stop / pause / locate | from? / / / beat | beat |
| transport.record | from?, countInBars?, punch:{start,end}? | |
| transport.status | | state, beat, seconds, bar, beatInBar |
| live.note | track, on, voice, key, cents, vel | no reply |
| live.bend / live.cc | track, semitones / track, cc, value | no reply |
| live.panic | | |
| meter.get | tracks? | {id:{peakL,peakR,rmsL,rmsR,clip,reduction?:{fxId:dB}}} (reduction: present gain reduction of the built-in compressors, gates and limiters, positive dB, 0 when bypassed; absent on tracks without one), master adds lufsM, lufsS, lufsI, truePeak |
| render.start (async) | file, from, to, format wav16/wav24/wav32f/flac, rate?, tail?, stems?, normalise: null, "peak" or LUFS number, dither? | ev render.progress, render.done{files,lufs,truePeak,seconds}, render.failed |
| render.cancel | job | |
| file.info / file.peaks / file.analyse | file | rate, channels, seconds / buckets / onsets, silence, pitch |

Events: `record.midi {track,notes}`, `record.audio {track,file,start,offset,beats}`, `clip.ready`, `clip.failed`, `fx.crashed {fx,name}`, `fx.notice {fx,name,code}` (code `copies_memory` or `copies_cpu`: no room for a further copy of the instrument, so chords with many different quarter-tone offsets are not all exact), `fx.changed {fx,index,value,text}` (edited in the plug-in's own window), `device.lost`, `transport.state`, `log`.

Track: `{id,name,kind:"track"|"bus"|"master",vol,pan,width,mute,solo,arm,monitor,input:{kind:"midi"|"audio",channel},output:"master"|busId,sends:[{to,level,pre}],clips:[...],automation:[{target,points:[[beat,value,shape]]}]}` where target is `vol`, `pan`, `mute`, `send:ID` or `fx:ID:PARAMID`, and shape is `hold`, `linear` or `smooth`.
MIDI clip: `{id,kind:"midi",pos,len,offset,loop,mute,transpose,notes:[{p,len,key,cents,vel}],ccs:[{p,cc,value}]}`. Audio clip: `{id,kind:"audio",file,pos,len,offset (seconds),gain,fadeIn,fadeOut (beats),reverse,rate,stretch,pitch,loop,mute}`.

`rate` is varispeed: 2 plays twice as fast and an octave higher. `stretch` (0.25 to 4, 1 = as recorded) is the length factor at unchanged pitch; `pitch` (-2400 to 2400 cents, 0 = as recorded) moves the pitch at unchanged length. They are independent and may be combined, with `rate` too. `offset` stays in seconds of the original file; `len` is the clip's length on the timeline and is not changed by the engine, so a client that stretches a whole clip multiplies `len` itself. Stretching is done once in the background into a temporary file (about 30 times real time) and adds no latency. Until it is ready the clip is silent: `track.put` then lists the clip in `preparing:[clip ids]`, and `clip.ready {track,clip}` or `clip.failed {track,clip,e}` follows. `render.start` waits for unfinished clips before it answers.

Parameter addressing: `index` is valid only for one loaded instance, because plug-ins reorder parameters between versions. Everything saved (automation, snapshots, chains, templates) uses the stable `ParamInfo.id`. The protocol accepts `param` (the stable id) wherever it accepts `index`, and `fx.changed` carries both.

Exclusive mode silences every other program on that device, the screen reader included. It is never the default and never chosen automatically; the client warns before turning it on.

## Python side
* `enginelink.py` starts the engine, matches replies to futures, never blocks NVDA's main thread for more than 50 ms outside a deliberate user action that announces it is loading, restarts a crashed engine and restores the project.
* `studio/` package: `model.py` (project, tracks, clips, automation; pure data), `history.py` (undo/redo), `projectfile.py` (.mqproj, atomic saves, autosave, backup), `sync.py` (model to engine), `actions.py` (every user operation as a function returning the sentence to speak), `window.py` (wx), `imports.py` / `exports.py`.
* No module in `studio/` except `window.py` imports wx or NVDA, so all of it is testable anywhere.
* Every user-visible string goes through `_()` with a translators comment.

## Rules
* Tests first for anything subtle. C++ tests run on Linux and under Wine; `python3 -m pytest tests` runs the Python side with NVDA stubs.
* A feature that has not been exercised by a test is not listed in the documentation as working.
* Files, comments and commits never mention AI tools.
