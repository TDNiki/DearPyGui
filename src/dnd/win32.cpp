#include "mvPyUtils.h"
#pragma hdrstop
#include "state.h"
#include "hdrop.h"
#include <windows.h>
#include <ole2.h>
#include <shellapi.h>
#include <shlobj.h>
#include <new>
#include <limits>

namespace dnd {
using Clock = std::chrono::steady_clock;
using Lock = std::lock_guard<std::recursive_mutex>;
static constexpr UINT WakeMessage = WM_APP + 0x31a;
static std::atomic<HWND> window{nullptr};
static std::atomic_bool notified{false};
static std::atomic<DWORD> owner{0};
static thread_local bool servicing=false, closeLater=false;
static thread_local unsigned depth=0;

bool same(const wchar_t* a,const wchar_t* b,size_t n) noexcept {
    return n<=INT_MAX && CompareStringOrdinal(a,int(n),b,int(n),TRUE)==CSTR_EQUAL;
}
void wake() noexcept {
    auto hwnd=window.load();
    if (hwnd && !notified.exchange(true) && !PostMessageW(hwnd,WakeMessage,0,0)) notified=false;
}
bool message(unsigned msg) noexcept {
    if (msg!=WakeMessage) return false;
    notified=false;
    return true;
}
bool inside() noexcept { return depth || servicing; }
bool deferClose() noexcept {
    if (!inside()) return false;
    closeLater=true;
    return true;
}
struct Guard {
    Guard() { ++depth; }
    ~Guard() {
        if (!--depth && closeLater && window.load()) {
            closeLater=false;
            PostMessageW(window.load(),WM_CLOSE,0,0);
        }
    }
};
static FORMATETC format() noexcept {
    return {CF_HDROP,nullptr,DVASPECT_CONTENT,-1,TYMED_HGLOBAL};
}
struct Medium {
    STGMEDIUM value{};
    bool acquired=false;
    ~Medium() { if (acquired) ReleaseStgMedium(&value); }
};
struct Measurement {
    Id queries=0,reads=0,releases=0,attrs=0;
    double provider=0,attributes=0,filter=0;
};
static Kind classify(const std::wstring& name,Measurement& times) {
    auto start=Clock::now();
    ++times.attrs;
    // The path passed back to Python always retains the source spelling.
    const wchar_t* query=name.c_str();
    std::wstring extended;
    if (name.size()>=MAX_PATH && name.compare(0,4,L"\\\\?\\") && name.compare(0,4,L"\\\\.\\")) {
        if (name.compare(0,2,L"\\\\")==0) extended=L"\\\\?\\UNC\\"+name.substr(2);
        else extended=L"\\\\?\\"+name;
        query=extended.c_str();
    }
    const DWORD attr=GetFileAttributesW(query);
    times.attributes+=elapsed(start);
    if (attr==INVALID_FILE_ATTRIBUTES) return Kind::unknown;
    return (attr&FILE_ATTRIBUTE_DIRECTORY) ? Kind::directory : Kind::file;
}
static const char* acquire(IDataObject* source,const Filter& filter,Packet& packet,Measurement& m,HRESULT& hr) {
    FORMATETC fmt=format();
    ++m.queries;
    auto start=Clock::now();
    hr=source->QueryGetData(&fmt);
    if (hr!=S_OK) { m.provider=elapsed(start); return "data_error"; }
    Medium medium;
    fmt=format();
    ++m.reads;
    hr=source->GetData(&fmt,&medium.value);
    m.provider=elapsed(start);
    if (FAILED(hr)) return "data_error";
    medium.acquired=true; ++m.releases;
    if (medium.value.tymed!=TYMED_HGLOBAL || !medium.value.hGlobal) return "data_error";
    start=Clock::now();
    auto* reason=decode(medium.value.hGlobal,filter,packet,[&](auto& name){return classify(name,m);});
    m.filter=elapsed(start)-m.attributes;
    return reason;
}
static int modifiers(DWORD keys) noexcept {
    return ((keys & MK_CONTROL) ? 1:0) | ((keys & MK_SHIFT) ? 2:0) | ((keys & MK_ALT) ? 4:0);
}
static bool convert(HWND hwnd,POINTL p,ImVec2& result) noexcept {
    POINT pt{p.x,p.y};
    result=ImVec2(-1,-1);
    RECT area{};
    if (!ScreenToClient(hwnd,&pt) || !GetClientRect(hwnd,&area)) return false;
    result=ImVec2(float(pt.x),float(pt.y));
    return PtInRect(&area,pt)!=0;
}
class Target final : public IDropTarget {
    std::atomic<ULONG> references{1};
    const HWND hwnd;
    const Id epoch;
    bool live() const noexcept {
        return state.epoch==epoch && state.registered && !state.closing && state.count && !closeLater;
    }
    HRESULT problem() noexcept {
        Lock lock(GContext->mutex);
        fail("ole",E_UNEXPECTED,"File drop operation failed");
        finish("data_error");
        return E_UNEXPECTED;
    }
public:
    Target(HWND h,Id e):hwnd(h),epoch(e){}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void** out) noexcept override {
        if (!out) return E_POINTER;
        *out=nullptr;
        if (id!=IID_IUnknown && id!=IID_IDropTarget) return E_NOINTERFACE;
        *out=static_cast<IDropTarget*>(this);
        AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() noexcept override { return ++references; }
    ULONG STDMETHODCALLTYPE Release() noexcept override {
        ULONG left=--references;
        if (!left) delete this;
        return left;
    }
    HRESULT STDMETHODCALLTYPE DragEnter(IDataObject* src,DWORD keys,POINTL p,DWORD* effect) noexcept override {
        if (!effect) return E_POINTER;
        bool copy=(*effect&DROPEFFECT_COPY)!=0;
        *effect=DROPEFFECT_NONE;
        if (!src || !GContext || inside() || hwnd!=window.load()) return S_OK;
        Guard guard;
        try {
            FORMATETC fmt=format();
            bool usable=src->QueryGetData(&fmt)==S_OK;
            ImVec2 pt;
            bool in=convert(hwnd,p,pt);
            Lock lock(GContext->mutex);
            ++state.stats.queries;
            if (!usable || !live()) { finish("cancel_or_exit"); return S_OK; }
            enter(pt,modifiers(keys),copy && in);
            if (state.drag.hit.serial) *effect=DROPEFFECT_COPY;
            return S_OK;
        } catch (...) { return problem(); }
    }
    HRESULT STDMETHODCALLTYPE DragOver(DWORD keys,POINTL p,DWORD* effect) noexcept override {
        if (!effect) return E_POINTER;
        bool copy=(*effect&DROPEFFECT_COPY)!=0;
        *effect=DROPEFFECT_NONE;
        if (!GContext || inside() || hwnd!=window.load()) return S_OK;
        Guard guard;
        try {
            ImVec2 pt;
            bool in=convert(hwnd,p,pt);
            Lock lock(GContext->mutex);
            if (live() && move(pt,modifiers(keys),copy && in,false,!in)) *effect=DROPEFFECT_COPY;
            return S_OK;
        } catch (...) { return problem(); }
    }
    HRESULT STDMETHODCALLTYPE DragLeave() noexcept override {
        if (!GContext || inside() || hwnd!=window.load()) return S_OK;
        Guard guard;
        Lock lock(GContext->mutex);
        if (live()) finish("cancel_or_exit");
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE Drop(IDataObject* src,DWORD keys,POINTL p,DWORD* effect) noexcept override {
        if (!effect) return E_POINTER;
        auto start=Clock::now();
        bool copy=(*effect&DROPEFFECT_COPY)!=0;
        *effect=DROPEFFECT_NONE;
        if (!GContext || inside() || hwnd!=window.load()) return S_OK;
        Guard guard;
        try {
            ImVec2 pt;
            bool in=convert(hwnd,p,pt);
            Id serial=0,session=0;
            std::shared_ptr<const Filter> filter;
            {
                Lock lock(GContext->mutex);
                if (!live() || !state.drag.active) return S_OK;
                if (!src || !in || !copy) { finish(!src?"data_error":!in?"outside":"effect"); return S_OK; }
                if (!move(pt,modifiers(keys),true)) { finish("outside"); return S_OK; }
                serial=state.drag.hit.serial; session=state.drag.id;
                auto* binding=current(state.drag.hit);
                if (!binding) { finish("outside"); return S_OK; }
                filter=binding->filter;
            }
            // Source code, GetFileAttributesW and ReleaseStgMedium can block
            // or re-enter. No Python objects, GIL or DPG lock in this section.
            Packet packet;
            Measurement m;
            HRESULT hr=S_OK;
            auto* reason=acquire(src,*filter,packet,m,hr);
            Lock lock(GContext->mutex);
            auto& t=state.stats;
            t.reads+=m.reads; t.releases+=m.releases; t.queries+=m.queries; t.attrs+=m.attrs;
            t.provider=m.provider; t.attributes=m.attributes; t.filter=m.filter;
            if (!live() || session!=state.drag.id || serial!=state.drag.hit.serial || !state.valid)
                finish("outside");
            else if (reason) {
                if (!strcmp(reason,"data_error") || !strcmp(reason,"limit")) fail("data",hr,reason);
                finish(reason);
            } else if (accept(std::move(packet))) *effect=DROPEFFECT_COPY;
            t.total=elapsed(start);
            return S_OK;
        } catch (...) { return problem(); }
    }
};
static Target* owned=nullptr;
static void unregisterTarget(HWND hwnd) noexcept {
    if (!owned) return;
    auto* previous=owned;
    owned=nullptr;
    auto hr=RevokeDragDrop(hwnd);
    previous->Release();
    OleUninitialize();
    Lock lock(GContext->mutex);
    ++state.stats.oleEnds;
    if (SUCCEEDED(hr)) ++state.stats.revocations;
    else fail("RevokeDragDrop",hr,"Cannot revoke file drop registration");
    state.registered=false;
}
void sync() noexcept {
    if (!syncRequested.load()) return;
    auto hwnd=window.load();
    if (!hwnd || inside() || owner.load()!=GetCurrentThreadId()) return;
    bool enable=false;
    Id epoch=0;
    {
        Lock lock(GContext->mutex);
        syncRequested=false;
        if (!state.dirty || state.closing) return;
        state.dirty=false;
        enable=state.count!=0;
        if (enable && owned) return;
        state.epoch=epoch=unique();
        cancel();
    }
    Guard guard;
    servicing=true;
    if (!enable) {
        unregisterTarget(hwnd);
        Lock lock(GContext->mutex);
        state.mode=state.count ? "pending":"disabled";
        state.stage=nullptr;
    } else {
        const char* stage="OleInitialize";
        HRESULT hr=OleInitialize(nullptr);
        const bool initialized=SUCCEEDED(hr);
        if (initialized) {
            stage="RegisterDragDrop";
            auto* target=new (std::nothrow) Target(hwnd,epoch);
            hr=target ? RegisterDragDrop(hwnd,target) : E_OUTOFMEMORY;
            if (SUCCEEDED(hr)) owned=target;
            else {
                if (target) target->Release();
                OleUninitialize();
            }
        }
        Lock lock(GContext->mutex);
        if (initialized) ++state.stats.oleStarts;
        if (owned) {
            ++state.stats.registrations;
            state.registered=true; state.mode="ready"; state.stage=nullptr;
        } else {
            if (initialized) ++state.stats.oleEnds;
            state.mode="error";
            fail(stage,hr,hr==RPC_E_CHANGED_MODE ? "Incompatible COM apartment" :
                hr==DRAGDROP_E_ALREADYREGISTERED ? "Window already has a drop target":"OLE registration failed");
        }
    }
    servicing=false;
}
void shown(void* value) noexcept {
    window=static_cast<HWND>(value);
    owner=GetCurrentThreadId();
    {
        Lock lock(GContext->mutex);
        state.closing=false; state.valid=false;
        state.dirty=state.count!=0;
        syncRequested=state.dirty;
        if (state.dirty && !value) {
            state.mode="error";
            fail("CreateWindow",DRAGDROP_E_INVALIDHWND,"No window handle");
        }
    }
    sync();
    if (owned) wake();
}
bool canDestroy() noexcept {
    if (inside()) return false;
    mvPySafeLockGuard lock(GContext->mutex);
    return !state.registered || owner.load()==GetCurrentThreadId();
}
void shutdown() noexcept {
    auto hwnd=window.load();
    if (!GContext || inside()) return;
    {
        Lock lock(GContext->mutex);
        if (state.closing) return;
        state.closing=true; state.valid=false; state.epoch=unique();
        cancel();
    }
    Guard guard;
    unregisterTarget(hwnd);
    window=nullptr;
    owner=0;
    closeLater=false;
    notified=false;
}
}
