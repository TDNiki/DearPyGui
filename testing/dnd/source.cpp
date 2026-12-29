// Test-only OLE source. It never moves the desktop cursor or injects input.
// Build as a separate DLL. Only exercise a window created by this test thread.
#include <windows.h>
#include <ole2.h>
#include <shlobj.h>
#include <cstring>
#include <new>
#include <atomic>

struct Counters { unsigned queries, reads, releases; };
struct Releaser final : IUnknown {
    ULONG refs=1;
    HGLOBAL memory;
    Counters* stats;
    Releaser(HGLOBAL h,Counters* s):memory(h),stats(s){}
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void** p) override {
        if (!p) return E_POINTER;
        *p=nullptr;
        if (id!=IID_IUnknown) return E_NOINTERFACE;
        *p=this; AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override {
        if (--refs) return refs;
        ++stats->releases;
        GlobalFree(memory);
        delete this;
        return 0;
    }
};
class Source final : public IDataObject {
public:
    ULONG refs=1;
    Counters stats{};
    const wchar_t* names=nullptr;
    unsigned units=0,mode=0;
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id,void** out) override {
        if (!out) return E_POINTER;
        *out=nullptr;
        if (id!=IID_IUnknown && id!=IID_IDataObject) return E_NOINTERFACE;
        *out=this; AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override { return --refs; }
    HRESULT STDMETHODCALLTYPE QueryGetData(FORMATETC* f) override {
        ++stats.queries;
        return mode!=1 && f && f->cfFormat==CF_HDROP && f->tymed==TYMED_HGLOBAL &&
            f->lindex==-1 && !f->ptd && f->dwAspect==DVASPECT_CONTENT ? S_OK : DV_E_FORMATETC;
    }
    HRESULT STDMETHODCALLTYPE GetData(FORMATETC*,STGMEDIUM* m) override {
        ++stats.reads;
        if (mode==2) return E_FAIL;
        if (mode==6) Sleep(75);
        auto h=GlobalAlloc(GHND,sizeof(DROPFILES)+size_t(units)*2);
        if (!h) return E_OUTOFMEMORY;
        auto* header=static_cast<DROPFILES*>(GlobalLock(h));
        if (!header) { GlobalFree(h); return E_OUTOFMEMORY; }
        header->pFiles=mode==4 ? 0xffffffffu : sizeof(DROPFILES);
        header->fWide=TRUE;
        if (mode==5) memset(header+1,'X',GlobalSize(h)-sizeof(DROPFILES));
        else if (units) memcpy(header+1,names,size_t(units)*2);
        GlobalUnlock(h);
        m->tymed=mode==3 ? TYMED_NULL : TYMED_HGLOBAL;
        m->hGlobal=h;
        m->pUnkForRelease=new (std::nothrow) Releaser(h,&stats);
        if (!m->pUnkForRelease) { GlobalFree(h); return E_OUTOFMEMORY; }
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetDataHere(FORMATETC*,STGMEDIUM*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE GetCanonicalFormatEtc(FORMATETC*,FORMATETC*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE SetData(FORMATETC*,STGMEDIUM*,BOOL) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE EnumFormatEtc(DWORD,IEnumFORMATETC**) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE DAdvise(FORMATETC*,DWORD,IAdviseSink*,DWORD*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE DUnadvise(DWORD) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE EnumDAdvise(IEnumSTATDATA**) override { return E_NOTIMPL; }
};
extern "C" __declspec(dllexport) int perform(HWND hwnd,int op,int x,int y,DWORD keys,
        DWORD effects,unsigned mode,const wchar_t* names,unsigned units,Counters* out) {
    DWORD pid=0;
    if (!hwnd || GetWindowThreadProcessId(hwnd,&pid)!=GetCurrentThreadId() ||
        pid!=GetCurrentProcessId()) return -1;
    // Private Win32 property is a test-only probe. Missing property means this
    // platform needs a real drag test, never a successful synthetic test.
    auto* target=static_cast<IDropTarget*>(GetPropW(hwnd,L"OleDropTargetInterface"));
    if (!target) return -2;
    POINT point{x,y};
    if (!ClientToScreen(hwnd,&point)) return -3;
    POINTL screen{point.x,point.y};
    Source src;
    src.mode=mode; src.names=names; src.units=units;
    target->AddRef();
    HRESULT result=E_INVALIDARG;
    switch (op) {
    case 0: result=target->DragEnter(&src,keys,screen,&effects); break;
    case 1: result=target->DragOver(keys,screen,&effects); break;
    case 2: result=target->DragLeave(); effects=0; break;
    case 3: result=target->Drop(&src,keys,screen,&effects); break;
    }
    target->Release();
    *out=src.stats;
    return FAILED(result) ? -4 : int(effects);
}

// Separate owner for the already-registered case. Never revoke anyone else's target.
struct Existing final : IDropTarget {
    ULONG refs=1;
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID id, void** out) override {
        if (!out) return E_POINTER;
        *out=nullptr;
        if (id!=IID_IUnknown && id!=IID_IDropTarget) return E_NOINTERFACE;
        *out=static_cast<IDropTarget*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override { return --refs; }
    HRESULT STDMETHODCALLTYPE DragEnter(IDataObject*,DWORD,POINTL,DWORD*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE DragOver(DWORD,POINTL,DWORD*) override { return E_NOTIMPL; }
    HRESULT STDMETHODCALLTYPE DragLeave() override { return S_OK; }
    HRESULT STDMETHODCALLTYPE Drop(IDataObject*,DWORD,POINTL,DWORD*) override { return E_NOTIMPL; }
};

extern "C" __declspec(dllexport) int existing(HWND hwnd,int op) {
    DWORD pid=0;
    if (!hwnd || GetWindowThreadProcessId(hwnd,&pid)!=GetCurrentThreadId() ||
        pid!=GetCurrentProcessId()) return 0;
    static Existing owner;
    if (!op) return RegisterDragDrop(hwnd,&owner)==S_OK;
    if (GetPropW(hwnd,L"OleDropTargetInterface")!=static_cast<IDropTarget*>(&owner)) return 0;
    if (op==2) return RevokeDragDrop(hwnd)==S_OK && owner.refs==1;
    return 1;
}
