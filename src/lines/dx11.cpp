#include "mvPyUtils.h"
#include "backend.h"
#include "mvWindowsSpecifics.h"
#include <wrl/client.h>
#include <deque>
#include <cstring>
#include "lines_vs.h"
#include "lines_ps.h"
#include "lines_coverVS.h"
#include "lines_coverPS.h"

namespace Lines {
using Microsoft::WRL::ComPtr;
struct Buffer {
    ComPtr<ID3D11Buffer> vb;
    UINT count=0, capacity=0;
};
namespace DX {
struct Material {
    float w,h,dpi,radius;
    ImVec4 color;
    float phase;
    UINT kind,options;
    float padding;
};
static_assert(sizeof(Material)==48);
struct Draw { Handle buffer; Material material; };
struct Query {
    ComPtr<ID3D11Query> disjoint,start,end;
    bool pending=false;
};
struct Device {
    ID3D11Device* device=nullptr;
    ID3D11DeviceContext* ctx=nullptr;
    ComPtr<ID3D11VertexShader> vs,coverVS;
    ComPtr<ID3D11PixelShader> ps,coverPS;
    ComPtr<ID3D11InputLayout> layout;
    ComPtr<ID3D11Buffer> constants;
    ComPtr<ID3D11RenderTargetView> mask;
    ComPtr<ID3D11ShaderResourceView> view;
    ComPtr<ID3D11BlendState> maximum;
    int width=0,height=0;
    Query ring[8];
    Query* active=nullptr;
    unsigned slot=0;
    std::deque<Draw> packets;
};
static Device gpu;
void reset() {gpu=Device{};}
static bool createShaders(ID3D11Device* d) {
    D3D11_INPUT_ELEMENT_DESC format[]={
        {"SEGMENT",0,DXGI_FORMAT_R32G32B32A32_FLOAT,0,0,D3D11_INPUT_PER_INSTANCE_DATA,1},
        {"META",0,DXGI_FORMAT_R32G32_FLOAT,0,16,D3D11_INPUT_PER_INSTANCE_DATA,1}};
    return SUCCEEDED(d->CreateVertexShader(lines_vs,sizeof(lines_vs),nullptr,&gpu.vs)) &&
           SUCCEEDED(d->CreatePixelShader(lines_ps,sizeof(lines_ps),nullptr,&gpu.ps)) &&
           SUCCEEDED(d->CreateVertexShader(lines_coverVS,sizeof(lines_coverVS),nullptr,&gpu.coverVS)) &&
           SUCCEEDED(d->CreatePixelShader(lines_coverPS,sizeof(lines_coverPS),nullptr,&gpu.coverPS)) &&
           SUCCEEDED(d->CreateInputLayout(format,2,lines_vs,sizeof(lines_vs),&gpu.layout));
}
static bool createResources(ID3D11Device* d) {
    D3D11_BUFFER_DESC cb{};
    cb.ByteWidth=sizeof(Material);
    cb.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
    D3D11_BLEND_DESC blend{};
    auto& t=blend.RenderTarget[0];
    t.BlendEnable=TRUE;
    t.SrcBlend=t.DestBlend=t.SrcBlendAlpha=t.DestBlendAlpha=D3D11_BLEND_ONE;
    t.BlendOp=t.BlendOpAlpha=D3D11_BLEND_OP_MAX;
    t.RenderTargetWriteMask=D3D11_COLOR_WRITE_ENABLE_RED;
    return SUCCEEDED(d->CreateBuffer(&cb,nullptr,&gpu.constants)) &&
           SUCCEEDED(d->CreateBlendState(&blend,&gpu.maximum));
}
static bool resize(int w,int h) {
    if(gpu.width==w && gpu.height==h && gpu.view) return true;
    gpu.view.Reset(); gpu.mask.Reset();
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width=w;desc.Height=h;desc.ArraySize=desc.MipLevels=desc.SampleDesc.Count=1;
    desc.Format=DXGI_FORMAT_R8_UNORM;
    desc.BindFlags=D3D11_BIND_SHADER_RESOURCE|D3D11_BIND_RENDER_TARGET;
    ComPtr<ID3D11Texture2D> tex;
    if(FAILED(gpu.device->CreateTexture2D(&desc,nullptr,&tex)) ||
       FAILED(gpu.device->CreateRenderTargetView(tex.Get(),nullptr,&gpu.mask)) ||
       FAILED(gpu.device->CreateShaderResourceView(tex.Get(),nullptr,&gpu.view))) return false;
    gpu.width=w;gpu.height=h;
    return true;
}
float windowDpi() {
    auto viewport=static_cast<mvViewportData*>(GContext->viewport->platformSpecifics);
    if(!viewport || !viewport->handle) return 1;
    float scale=ImGui_ImplWin32_GetDpiScaleForHwnd(viewport->handle);
    return scale>0 && std::isfinite(scale)?scale:1;
}
const char* prepare(float& dpi) {
    auto g=static_cast<mvGraphics_D3D11*>(GContext->graphics.backendSpecifics);
    if(!g || !g->device || !g->deviceContext || g->device->GetFeatureLevel()<D3D_FEATURE_LEVEL_11_0)
        return "unsupported_backend";
    if(FAILED(g->device->GetDeviceRemovedReason())) return "device_lost";
    dpi=frameDpi();
    if(gpu.device!=g->device) {
        reset();
        gpu.device=g->device;gpu.ctx=g->deviceContext;
        // Test-only fault injection at the same boundaries as resource creation.
        const char* fault=std::getenv("DPG_LINES_FAULT");
        if(fault && !std::strcmp(fault,"device_lost")) {reset();return "device_lost";}
        if(fault && !std::strcmp(fault,"unsupported_backend")) {reset();return "unsupported_backend";}
        if((fault && !std::strcmp(fault,"shader_error")) || !createShaders(gpu.device)) {
            reset();return "shader_error";
        }
        if((fault && !std::strcmp(fault,"buffer_error")) || !createResources(gpu.device)) {
            reset();return "buffer_error";
        }
    }
    auto size=ImGui::GetIO().DisplaySize;
    if(!resize(int(size.x),int(size.y))) return "buffer_error";
    return "";
}
bool upload(Handle& handle,const Segment* data,size_t n,size_t capacity) {
    if(n==0 || n>capacity || capacity>UINT_MAX/sizeof(Segment)) return false;
    // A queued ImDrawCmd can still reference this handle. Never overwrite
    // its data before the draw callback runs. WRITE_DISCARD handles GPU use.
    const bool reuse=handle && handle.use_count()==1 && handle->capacity==capacity;
    auto next=reuse?handle:std::make_shared<Buffer>();
    if(!reuse) {
        D3D11_BUFFER_DESC desc{};
        desc.ByteWidth=UINT(sizeof(Segment)*capacity);
        desc.Usage=D3D11_USAGE_DYNAMIC;
        desc.BindFlags=D3D11_BIND_VERTEX_BUFFER;
        desc.CPUAccessFlags=D3D11_CPU_ACCESS_WRITE;
        if(FAILED(gpu.device->CreateBuffer(&desc,nullptr,&next->vb))) return false;
        next->capacity=UINT(capacity);
        ++metrics.creates;
    }
    D3D11_MAPPED_SUBRESOURCE mapped{};
    if(FAILED(gpu.ctx->Map(next->vb.Get(),0,D3D11_MAP_WRITE_DISCARD,0,&mapped))) return false;
    std::memcpy(mapped.pData,data,n*sizeof(Segment));
    gpu.ctx->Unmap(next->vb.Get(),0);
    if(reuse) ++metrics.discards;
    metrics.uploadedBytes+=n*sizeof(Segment);
    next->count=UINT(n);
    handle=std::move(next);
    return true;
}

// Timestamp queries are polled without waiting. The interval spans all
// line callbacks in the frame and can include intervening ImGui commands.
static void beginTimer() {
    if(gpu.active) return;
    auto& q=gpu.ring[gpu.slot%8];
    if(q.pending) return;
    if(!q.end) {
        D3D11_QUERY_DESC disjoint{D3D11_QUERY_TIMESTAMP_DISJOINT,0}, stamp{D3D11_QUERY_TIMESTAMP,0};
        if(FAILED(gpu.device->CreateQuery(&disjoint,q.disjoint.ReleaseAndGetAddressOf())) ||
           FAILED(gpu.device->CreateQuery(&stamp,q.start.ReleaseAndGetAddressOf())) ||
           FAILED(gpu.device->CreateQuery(&stamp,&q.end))) return;
    }
    gpu.ctx->Begin(q.disjoint.Get());
    gpu.ctx->End(q.start.Get());
    gpu.active=&q;
    ++gpu.slot;
}
void finish() {
    if(!gpu.ctx) return;
    if(auto q=gpu.active) {
        gpu.ctx->End(q->end.Get());
        gpu.ctx->End(q->disjoint.Get());
        q->pending=true;
        gpu.active=nullptr;
    }
    for(auto& q:gpu.ring) if(q.pending) {
        D3D11_QUERY_DATA_TIMESTAMP_DISJOINT d{};
        UINT64 a,b;
        auto get=[](ID3D11Query* query,auto& out) {
            return gpu.ctx->GetData(query,&out,sizeof(out),D3D11_ASYNC_GETDATA_DONOTFLUSH)==S_OK;
        };
        if(get(q.disjoint.Get(),d) && get(q.start.Get(),a) && get(q.end.Get(),b)) {
            if(d.Disjoint || !d.Frequency || b<a) ++metrics.disjoint;
            else {metrics.gpuMs=1000.0*(b-a)/d.Frequency;++metrics.gpuSamples;}
            q.pending=false;
        }
    }
    gpu.packets.clear();
}
static void draw(const ImDrawList*,const ImDrawCmd* cmd) {
    auto& packet=*static_cast<Draw*>(cmd->UserCallbackData);
    auto& mat=packet.material;
    auto c=gpu.ctx;
    beginTimer();
    // ImGui resets its own pipeline with the following reset callback.
    // Preserve the extra slots touched by the mask and pixel constants.
    ComPtr<ID3D11Buffer> prevCB;
    c->PSGetConstantBuffers(0,1,&prevCB);
    auto rect=cmd->ClipRect;
    D3D11_RECT clip{LONG(std::ceil(rect.x)),LONG(std::ceil(rect.y)),LONG(rect.z),LONG(rect.w)};
    c->RSSetScissorRects(1,&clip);
    UINT stride=sizeof(Segment),offset=0;
    c->IASetInputLayout(gpu.layout.Get());
    c->IASetVertexBuffers(0,1,packet.buffer->vb.GetAddressOf(),&stride,&offset);
    c->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
    c->VSSetShader(gpu.vs.Get(),nullptr,0);
    c->PSSetShader(gpu.ps.Get(),nullptr,0);
    c->UpdateSubresource(gpu.constants.Get(),0,nullptr,&mat,0,0);
    c->VSSetConstantBuffers(0,1,gpu.constants.GetAddressOf());
    c->PSSetConstantBuffers(0,1,gpu.constants.GetAddressOf());
    ComPtr<ID3D11RenderTargetView> rt;
    ComPtr<ID3D11DepthStencilView> depth;
    ComPtr<ID3D11BlendState> blend;
    FLOAT factor[4]; UINT mask;
    bool transparent=(mat.options&8)!=0;
    if(transparent) {
        c->OMGetRenderTargets(1,&rt,&depth);
        c->OMGetBlendState(&blend,factor,&mask);
        c->OMSetRenderTargets(1,gpu.mask.GetAddressOf(),nullptr);
        c->OMSetBlendState(gpu.maximum.Get(),nullptr,~0u);
        const float zero[4]={};
        c->ClearRenderTargetView(gpu.mask.Get(),zero);
    }
    c->DrawInstanced(4,packet.buffer->count,0,0);
    ++metrics.draws;
    if(transparent) {
        c->OMSetRenderTargets(1,rt.GetAddressOf(),depth.Get());
        c->OMSetBlendState(blend.Get(),factor,mask);
        ComPtr<ID3D11ShaderResourceView> prev;
        c->PSGetShaderResources(0,1,&prev);
        c->PSSetShaderResources(0,1,gpu.view.GetAddressOf());
        c->VSSetShader(gpu.coverVS.Get(),nullptr,0);
        c->PSSetShader(gpu.coverPS.Get(),nullptr,0);
        c->Draw(3,0);
        ++metrics.draws;
        c->PSSetShaderResources(0,1,prev.GetAddressOf());
    }
    c->PSSetConstantBuffers(0,1,prevCB.GetAddressOf());
}
void enqueue(ImDrawList& dl,Handle handle,const Style& s,float width,float dpi,ImU32 col) {
    bool aa=s.aa<0?(dl.Flags&ImDrawListFlags_AntiAliasedLines)!=0:s.aa!=0;
    auto color=ImGui::ColorConvertU32ToFloat4(col);
    UINT flags=(s.round?1:0)|(aa?2:0)|(s.peaks?4:0)|(color.w<1?8:0);
    Material mat{float(gpu.width),float(gpu.height),dpi,float(s.width?s.width:width)*dpi/2,
                 color,float(s.phase),UINT(s.kind),flags,0};
    gpu.packets.push_back({std::move(handle),mat});
    dl.AddCallback(draw,&gpu.packets.back());
    dl.AddCallback(ImDrawCallback_ResetRenderState,nullptr);
}
}
}
