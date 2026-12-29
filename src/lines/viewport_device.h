#pragma once
#ifdef _WIN32
#include <d3d11.h>
#include <wrl/client.h>
#include <Python.h>

// Used only from mvGraphics_win32.cpp, with setup/teardown serialized by DPG.
// The immediate context, swap chain, window and views always belong to a viewport.
// Keep at most one clean device across viewports. On the affected NVIDIA driver
// each fresh hardware device that presents retains two section/mutex pairs even
// after all application COM references reach zero.
namespace ViewportDevice {
using Microsoft::WRL::ComPtr;
static ID3D11Device* cached = nullptr;
static bool defaultAdapter = false;
static bool registered = false;

static void clear() noexcept {
    ID3D11Device* old = cached;
    cached = nullptr;
    if (old) old->Release();
}

static void finalize() noexcept {
    clear();
    registered = false;
}

static bool factoryFor(ID3D11Device* device, IDXGIAdapter* requested, IDXGIFactory1** factory) {
    ComPtr<IDXGIDevice> dx;
    ComPtr<IDXGIAdapter> actual;
    if (FAILED(device->QueryInterface(IID_PPV_ARGS(&dx))) ||
        FAILED(dx->GetAdapter(&actual))) return false;
    DXGI_ADAPTER_DESC desc{}, wanted{};
    if (FAILED(actual->GetDesc(&desc)) || desc.VendorId != 0x10de) return false;
    if (requested && (FAILED(requested->GetDesc(&wanted)) ||
        desc.AdapterLuid.LowPart != wanted.AdapterLuid.LowPart ||
        desc.AdapterLuid.HighPart != wanted.AdapterLuid.HighPart)) return false;
    return SUCCEEDED(actual->GetParent(IID_PPV_ARGS(factory))) && (*factory)->IsCurrent();
}

static bool create(IDXGIAdapter* requested, DXGI_SWAP_CHAIN_DESC& desc, mvGraphics_D3D11& g) {
    if (cached) {
        ComPtr<IDXGIFactory1> factory;
        if (defaultAdapter == (requested == nullptr) && SUCCEEDED(cached->GetDeviceRemovedReason()) &&
            factoryFor(cached,requested,factory.GetAddressOf()) &&
            SUCCEEDED(factory->CreateSwapChain(cached,&desc,&g.swapChain))) {
            cached->AddRef();
            g.device = cached;
            g.device->GetImmediateContext(&g.deviceContext);
            return true;
        }
        // Hot-plug, adapter switch, device removal or failed recreation.
        clear();
    }
    const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_0,D3D_FEATURE_LEVEL_10_0};
    const auto type = requested ? D3D_DRIVER_TYPE_UNKNOWN : D3D_DRIVER_TYPE_HARDWARE;
    if (FAILED(D3D11CreateDeviceAndSwapChain(requested,type,nullptr,0,levels,2,
        D3D11_SDK_VERSION,&desc,&g.swapChain,&g.device,nullptr,&g.deviceContext))) return false;
    ComPtr<IDXGIFactory1> factory;
    if (factoryFor(g.device,requested,factory.GetAddressOf())) {
        if (!registered) registered = Py_AtExit(finalize) == 0;
        if (registered) {
            g.device->AddRef();
            cached = g.device;
            defaultAdapter = requested == nullptr;
        }
    }
    return true;
}

static void release(mvGraphics_D3D11& g) noexcept {
    if (g.deviceContext) g.deviceContext->ClearState();
    if (g.target) g.target->Release();
    if (g.backBuffer) g.backBuffer->Release();
    if (g.swapChain) {
        BOOL fullscreen = FALSE;
        if (SUCCEEDED(g.swapChain->GetFullscreenState(&fullscreen,nullptr)) && fullscreen)
            g.swapChain->SetFullscreenState(FALSE,nullptr);
        g.swapChain->Release();
    }
    if (g.deviceContext) {
        g.deviceContext->Flush();
        g.deviceContext->Release();
    }
    if (g.device) {
        if (g.device == cached && FAILED(g.device->GetDeviceRemovedReason())) clear();
        g.device->Release();
    }
    g = {};
}
}
#endif
