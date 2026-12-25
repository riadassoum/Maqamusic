// Small COM-style helpers and host objects shared by the VST3 host code.
#pragma once
#include <algorithm>
#include <atomic>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>
#include "pluginterfaces/base/funknown.h"
#include "pluginterfaces/base/ibstream.h"
#include "pluginterfaces/base/ipluginbase.h"
#include "pluginterfaces/gui/iplugview.h"
#include "pluginterfaces/gui/iplugviewcontentscalesupport.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivstcomponent.h"
#include "pluginterfaces/vst/ivsteditcontroller.h"
#include "pluginterfaces/vst/ivstevents.h"
#include "pluginterfaces/vst/ivsthostapplication.h"
#include "pluginterfaces/vst/ivstmessage.h"
#include "pluginterfaces/vst/ivstmidicontrollers.h"
#include "pluginterfaces/vst/ivstnoteexpression.h"
#include "pluginterfaces/vst/ivstparameterchanges.h"
#include "pluginterfaces/vst/ivstpluginterfacesupport.h"
#include "pluginterfaces/vst/ivstprocesscontext.h"
#include "pluginterfaces/vst/ivstunits.h"
#include "host/util.h"

namespace mq::host::v3 {
using namespace Steinberg;

template <class T> IPtr<T> queryAs(FUnknown* u, const TUID iid) {
    T* out = nullptr;
    if (u && u->queryInterface(iid, reinterpret_cast<void**>(&out)) == kResultOk && out) return IPtr<T>(out, false);
    return IPtr<T>();
}
#define MQ_QUERY(T, obj) queryAs<T>(obj, INLINE_UID_OF(T))

inline bool same(const TUID a, const TUID b) { return memcmp(a, b, 16) == 0; }

// Reference counting for objects made with new.
#define MQ_REFCOUNTED                                                              \
    std::atomic<int32> refs{1};                                                    \
    uint32 PLUGIN_API addRef() override { return uint32(++refs); }                 \
    uint32 PLUGIN_API release() override {                                         \
        int32 n = --refs;                                                          \
        if (n == 0) delete this;                                                   \
        return uint32(n);                                                          \
    }
// For objects that live as long as their owner or the process.
#define MQ_STATIC_REFS                                       \
    uint32 PLUGIN_API addRef() override { return 1000; }     \
    uint32 PLUGIN_API release() override { return 1000; }
#define MQ_IFACE(T) if (same(iid, INLINE_UID_OF(T))) { addRef(); *obj = static_cast<T*>(this); return kResultOk; }
#define MQ_QUERY_BEGIN tresult PLUGIN_API queryInterface(const TUID iid, void** obj) override { if (!obj) return kInvalidArgument;
#define MQ_QUERY_END(First) if (same(iid, INLINE_UID_OF(FUnknown))) { addRef(); *obj = static_cast<First*>(this); return kResultOk; } *obj = nullptr; return kNoInterface; }

class Stream final : public IBStream, public ISizeableStream {
    int64 at = 0;
public:
    std::vector<uint8_t> data;
    Stream() = default;
    Stream(const uint8_t* p, size_t n) : data(p, p + n) {}
    virtual ~Stream() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(IBStream) MQ_IFACE(ISizeableStream) MQ_QUERY_END(IBStream)
    tresult PLUGIN_API read(void* b, int32 n, int32* got) override {
        int64 k = std::max<int64>(0, std::min<int64>(n, int64(data.size()) - at));
        if (k) memcpy(b, data.data() + at, size_t(k));
        at += k;
        if (got) *got = int32(k);
        return kResultOk;
    }
    tresult PLUGIN_API write(void* b, int32 n, int32* put) override {
        if (n < 0 || at + n > (int64(1) << 30)) return kResultFalse;
        if (at + n > int64(data.size())) data.resize(size_t(at + n));
        if (n) memcpy(data.data() + at, b, size_t(n));
        at += n;
        if (put) *put = n;
        return kResultOk;
    }
    tresult PLUGIN_API seek(int64 pos, int32 mode, int64* result) override {
        int64 p = mode == kIBSeekSet ? pos : mode == kIBSeekCur ? at + pos : int64(data.size()) + pos;
        at = std::max<int64>(0, p);
        if (result) *result = at;
        return kResultOk;
    }
    tresult PLUGIN_API tell(int64* pos) override { if (!pos) return kInvalidArgument; *pos = at; return kResultOk; }
    tresult PLUGIN_API getStreamSize(int64& n) override { n = int64(data.size()); return kResultOk; }
    tresult PLUGIN_API setStreamSize(int64 n) override { if (n < 0 || n > (int64(1) << 30)) return kInvalidArgument; data.resize(size_t(n)); return kResultOk; }
};

class Attributes final : public Vst::IAttributeList {
    struct Value { int kind = 0; int64 i = 0; double f = 0; std::u16string s; std::vector<uint8_t> b; };
    std::map<std::string, Value> m;
    Value* get(AttrID id, int kind) { auto it = m.find(id ? id : ""); return it != m.end() && it->second.kind == kind ? &it->second : nullptr; }
public:
    virtual ~Attributes() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IAttributeList) MQ_QUERY_END(Vst::IAttributeList)
    tresult PLUGIN_API setInt(AttrID id, int64 v) override { if (!id) return kInvalidArgument; Value x; x.kind = 1; x.i = v; m[id] = x; return kResultOk; }
    tresult PLUGIN_API getInt(AttrID id, int64& v) override { auto* x = get(id, 1); if (!x) return kResultFalse; v = x->i; return kResultOk; }
    tresult PLUGIN_API setFloat(AttrID id, double v) override { if (!id) return kInvalidArgument; Value x; x.kind = 2; x.f = v; m[id] = x; return kResultOk; }
    tresult PLUGIN_API getFloat(AttrID id, double& v) override { auto* x = get(id, 2); if (!x) return kResultFalse; v = x->f; return kResultOk; }
    tresult PLUGIN_API setString(AttrID id, const Vst::TChar* s) override { if (!id || !s) return kInvalidArgument; Value x; x.kind = 3; x.s = reinterpret_cast<const char16_t*>(s); m[id] = x; return kResultOk; }
    tresult PLUGIN_API getString(AttrID id, Vst::TChar* s, uint32 bytes) override {
        auto* x = get(id, 3);
        if (!x || !s || bytes < 2) return kResultFalse;
        size_t n = std::min<size_t>(x->s.size(), bytes / 2 - 1);
        memcpy(s, x->s.data(), n * 2);
        s[n] = 0;
        return kResultOk;
    }
    tresult PLUGIN_API setBinary(AttrID id, const void* d, uint32 n) override {
        if (!id || (!d && n)) return kInvalidArgument;
        Value x;
        x.kind = 4;
        if (n) x.b.assign(static_cast<const uint8_t*>(d), static_cast<const uint8_t*>(d) + n);
        m[id] = x;
        return kResultOk;
    }
    tresult PLUGIN_API getBinary(AttrID id, const void*& d, uint32& n) override { auto* x = get(id, 4); if (!x) return kResultFalse; d = x->b.data(); n = uint32(x->b.size()); return kResultOk; }
};

class Message final : public Vst::IMessage {
    std::string id;
    IPtr<Attributes> attrs = owned(new Attributes);
public:
    virtual ~Message() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IMessage) MQ_QUERY_END(Vst::IMessage)
    FIDString PLUGIN_API getMessageID() override { return id.c_str(); }
    void PLUGIN_API setMessageID(FIDString s) override { id = s ? s : ""; }
    Vst::IAttributeList* PLUGIN_API getAttributes() override { return attrs; }
};

class HostApp final : public Vst::IHostApplication, public Vst::IPlugInterfaceSupport {
public:
    virtual ~HostApp() = default;
    static HostApp& get() { static HostApp* h = new HostApp; return *h; }
    MQ_STATIC_REFS
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IHostApplication) MQ_IFACE(Vst::IPlugInterfaceSupport) MQ_QUERY_END(Vst::IHostApplication)
    tresult PLUGIN_API getName(Vst::String128 name) override {
        auto s = toUtf16("Maqamusic");
        memcpy(name, s.c_str(), (s.size() + 1) * 2);
        return kResultOk;
    }
    tresult PLUGIN_API createInstance(TUID cid, TUID, void** obj) override {
        if (same(cid, INLINE_UID_OF(Vst::IMessage))) { *obj = static_cast<Vst::IMessage*>(new Message); return kResultOk; }
        if (same(cid, INLINE_UID_OF(Vst::IAttributeList))) { *obj = static_cast<Vst::IAttributeList*>(new Attributes); return kResultOk; }
        *obj = nullptr;
        return kResultFalse;
    }
    tresult PLUGIN_API isPlugInterfaceSupported(const TUID iid) override {
        for (auto* x : {&INLINE_UID_OF(Vst::IAudioProcessor), &INLINE_UID_OF(Vst::IComponent), &INLINE_UID_OF(Vst::IEditController), &INLINE_UID_OF(Vst::IConnectionPoint),
                        &INLINE_UID_OF(Vst::IMidiMapping), &INLINE_UID_OF(Vst::INoteExpressionController), &INLINE_UID_OF(Vst::IUnitInfo), &INLINE_UID_OF(IPlugView), &INLINE_UID_OF(IPlugViewContentScaleSupport)})
            if (same(iid, *x)) return kResultTrue;
        return kResultFalse;
    }
};

// Passes messages between component and controller, but only ever on the main
// thread: what arrives elsewhere waits for deliver().
class Connection final : public Vst::IConnectionPoint {
    IPtr<Vst::IConnectionPoint> from, to;
    std::mutex m;
    std::vector<IPtr<Vst::IMessage>> waiting;
    bool (*onMain)();
public:
    Connection(Vst::IConnectionPoint* f, Vst::IConnectionPoint* t, bool (*isMain)()) : from(f), to(t), onMain(isMain) {}
    virtual ~Connection() = default;
    MQ_REFCOUNTED
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IConnectionPoint) MQ_QUERY_END(Vst::IConnectionPoint)
    void open() { from->connect(this); }
    tresult PLUGIN_API connect(Vst::IConnectionPoint*) override { return kResultOk; }
    tresult PLUGIN_API disconnect(Vst::IConnectionPoint*) override { return kResultOk; }
    tresult PLUGIN_API notify(Vst::IMessage* msg) override {
        if (!msg) return kInvalidArgument;
        if (onMain()) return to ? to->notify(msg) : kResultFalse;
        std::lock_guard<std::mutex> l(m);
        if (waiting.size() < 4096) waiting.push_back(IPtr<Vst::IMessage>(msg));
        return kResultOk;
    }
    void deliver() {
        std::vector<IPtr<Vst::IMessage>> w;
        { std::lock_guard<std::mutex> l(m); w.swap(waiting); }
        for (auto& x : w) if (to) to->notify(x);
    }
    void close() {
        if (from) from->disconnect(this);
        from.reset();
        to.reset();
        std::lock_guard<std::mutex> l(m);
        waiting.clear();
    }
};

// Parameter changes for one block, without allocation.
class ParamQueue final : public Vst::IParamValueQueue {
public:
    static constexpr int kPoints = 64;
    Vst::ParamID id = 0;
    int n = 0;
    struct { int32 at; double v; } pts[kPoints];
    virtual ~ParamQueue() = default;
    MQ_STATIC_REFS
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IParamValueQueue) MQ_QUERY_END(Vst::IParamValueQueue)
    Vst::ParamID PLUGIN_API getParameterId() override { return id; }
    int32 PLUGIN_API getPointCount() override { return n; }
    tresult PLUGIN_API getPoint(int32 i, int32& at, Vst::ParamValue& v) override { if (i < 0 || i >= n) return kResultFalse; at = pts[i].at; v = pts[i].v; return kResultOk; }
    tresult PLUGIN_API addPoint(int32 at, Vst::ParamValue v, int32& index) override {
        int i = n;
        while (i > 0 && pts[i - 1].at > at) --i;
        if (i > 0 && pts[i - 1].at == at) { pts[i - 1].v = v; index = i - 1; return kResultOk; }
        if (n == kPoints) { pts[std::max(0, i - 1)].v = v; index = std::max(0, i - 1); return kResultOk; }
        for (int k = n; k > i; --k) pts[k] = pts[k - 1];
        pts[i].at = at;
        pts[i].v = v;
        ++n;
        index = i;
        return kResultOk;
    }
};
class ParamChanges final : public Vst::IParameterChanges {
    std::unique_ptr<ParamQueue[]> q;
    int cap, n = 0;
public:
    explicit ParamChanges(int queues) : q(new ParamQueue[size_t(queues)]), cap(queues) {}
    virtual ~ParamChanges() = default;
    MQ_STATIC_REFS
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IParameterChanges) MQ_QUERY_END(Vst::IParameterChanges)
    void clear() { n = 0; }
    bool full() const { return n >= cap - 128; }
    int32 PLUGIN_API getParameterCount() override { return n; }
    Vst::IParamValueQueue* PLUGIN_API getParameterData(int32 i) override { return i >= 0 && i < n ? &q[size_t(i)] : nullptr; }
    Vst::IParamValueQueue* PLUGIN_API addParameterData(const Vst::ParamID& id, int32& index) override {
        for (int i = 0; i < n; ++i) if (q[size_t(i)].id == id) { index = i; return &q[size_t(i)]; }
        if (n >= cap) return nullptr;
        q[size_t(n)].id = id;
        q[size_t(n)].n = 0;
        index = n;
        return &q[size_t(n++)];
    }
    void add(Vst::ParamID id, int32 at, double v) { int32 i; if (auto* x = addParameterData(id, i)) x->addPoint(at, std::max(0.0, std::min(1.0, v)), i); }
};
class EventList final : public Vst::IEventList {
    std::vector<Vst::Event> e;
    int n = 0;
public:
    explicit EventList(int cap) : e(size_t(cap)) {}
    virtual ~EventList() = default;
    MQ_STATIC_REFS
    MQ_QUERY_BEGIN MQ_IFACE(Vst::IEventList) MQ_QUERY_END(Vst::IEventList)
    void clear() { n = 0; }
    Vst::Event* add(int32 at, uint16 type) {
        if (n >= int(e.size())) return nullptr;
        auto& x = e[size_t(n++)];
        memset(static_cast<void*>(&x), 0, sizeof x);
        x.sampleOffset = at;
        x.type = type;
        return &x;
    }
    int32 PLUGIN_API getEventCount() override { return n; }
    tresult PLUGIN_API getEvent(int32 i, Vst::Event& x) override { if (i < 0 || i >= n) return kResultFalse; x = e[size_t(i)]; return kResultOk; }
    tresult PLUGIN_API addEvent(Vst::Event& x) override { if (n >= int(e.size())) return kResultFalse; e[size_t(n++)] = x; return kResultOk; }
};

}  // namespace mq::host::v3
