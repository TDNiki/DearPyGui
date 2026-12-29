// Real Windows Shell data object for temporary test files. Does not drive the
// desktop or impersonate an interactive Explorer drag; T16 remains separate.
#include <windows.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <wrl/client.h>
#include <array>
using Microsoft::WRL::ComPtr;

extern "C" __declspec(dllexport) HRESULT shell_drop(HWND hwnd,int x,int y,UINT count,
        const wchar_t* const* names,DWORD* result) {
    DWORD pid=0;
    if (!hwnd || GetWindowThreadProcessId(hwnd,&pid)!=GetCurrentThreadId() ||
        pid!=GetCurrentProcessId() || !result || !count || count>16) return E_INVALIDARG;
    auto* registered=static_cast<IDropTarget*>(GetPropW(hwnd,L"OleDropTargetInterface"));
    if (!registered) return E_UNEXPECTED;
    ComPtr<IDropTarget> target=registered;
    std::array<PIDLIST_ABSOLUTE,16> ids{};
    ComPtr<IShellItemArray> items;
    HRESULT hr=S_OK;
    for (UINT i=0;i<count && SUCCEEDED(hr);++i)
        hr=SHParseDisplayName(names[i],nullptr,&ids[i],0,nullptr);
    std::array<PCIDLIST_ABSOLUTE,16> views{};
    for (UINT i=0;i<count;++i) views[i]=ids[i];
    if (SUCCEEDED(hr)) hr=SHCreateShellItemArrayFromIDLists(count,views.data(),items.GetAddressOf());
    for (auto id:ids) CoTaskMemFree(id);
    if (FAILED(hr)) return hr;
    ComPtr<IDataObject> data;
    hr=items->BindToHandler(nullptr,BHID_DataObject,IID_PPV_ARGS(data.GetAddressOf()));
    if (FAILED(hr)) return hr;
    POINT pt{x,y};
    if (!ClientToScreen(hwnd,&pt)) return E_FAIL;
    POINTL screen{pt.x,pt.y};
    DWORD effect=DROPEFFECT_COPY;
    hr=target->DragEnter(data.Get(),MK_LBUTTON,screen,&effect);
    if (FAILED(hr)) return hr;
    if (!effect) { target->DragLeave(); *result=0; return S_OK; }
    effect=DROPEFFECT_COPY;
    hr=target->Drop(data.Get(),0,screen,&effect);
    *result=effect;
    return hr;
}
