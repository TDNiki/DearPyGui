// One instance per source span (or long-span block). No dash subdivision.
cbuffer Material : register(b0) {
    float2 extent;
    float dpi;
    float radius;
    float4 color;
    float phase;
    uint kind;
    uint options; // 1 round, 2 AA, 4 peak protection, 8 coverage only
    float pad;
};
struct Vertex {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
    nointerpolation float3 span : TEXCOORD1;
};
Vertex vs(float4 seg : SEGMENT, float2 meta : META, uint id : SV_VertexID) {
    Vertex v;
    float len=length(seg.zw);
    float2 axis=len>0 ? seg.zw/len : float2(1,0);
    float margin=max(radius,dpi)+1;
    float2 uv=float2((id&1)?len+margin:-margin,(id&2)?margin:-margin);
    float2 p=seg.xy+uv.x*axis+uv.y*float2(-axis.y,axis.x);
    v.pos=float4(p/extent*float2(2,-2)+float2(-1,1),0,1);
    v.uv=uv/dpi;
    v.span=float3(len/dpi,meta);
    return v;
}

float dotDist(float2 uv,float center,float len,float r) {
    return center>=-0.0001 && center<=len+0.0001 ? length(uv-float2(center,0))-r : 1e6;
}
float dashDist(float2 uv,float a,float b,float len,uint flags,float r) {
    float lo=max(a,0),hi=min(b,len);
    if(hi<=lo) return 1e6;
    float outside=max(lo-uv.x,uv.x-hi);
    bool roundLeft=(options&1) || (!(flags&1) && a<0);
    bool roundRight=(options&1) || (!(flags&2) && b>len);
    if((uv.x<lo && roundLeft) || (uv.x>hi && roundRight))
        return length(float2(outside,uv.y))-r;
    return max(outside,abs(uv.y)-r);
}
float4 ps(Vertex v) : SV_Target {
    float len=v.span.x, s=v.span.y+phase, r=radius/dpi;
    uint flags=(uint)v.span.z;
    float2 uv=v.uv;
    float d=1e6;
    if(flags&8) d=length(uv)-max(1.0,r);
    else if(kind==0) d=dashDist(uv,-1,len+1,len,flags,r);
    else {
        float period=kind==1?12:(kind==2?6:(kind==3?18:22));
        float dash=kind==1?8:10;
        float start=floor((s+clamp(uv.x,0,len))/period)*period-s;
        if(kind==2) {
            d=min(dotDist(uv,start,len,r),dotDist(uv,start+period,len,r));
        } else {
            d=min(dashDist(uv,start,start+dash,len,flags,r),
                  dashDist(uv,start+period,start+period+dash,len,flags,r));
            if(kind>=3) {
                d=min(d,dotDist(uv,start+14,len,r));
                d=min(d,dotDist(uv,start+14-period,len,r));
                if(kind==4) {
                    d=min(d,dotDist(uv,start+18,len,r));
                    d=min(d,dotDist(uv,start+18-period,len,r));
                }
            }
        }
        float rem=s-floor(s/period)*period;
        bool gap=kind==2 ? rem>0 : rem>dash;
        if((options&4) && (flags&4) && gap)
            d=min(d,length(uv)-max(1.0,r));
    }
    float alpha=(options&2)?saturate(0.5-d*dpi):(d<=0?1:0);
    return (options&8)?alpha.xxxx:float4(color.rgb,alpha*color.a);
}
float4 coverVS(uint id : SV_VertexID) : SV_Position {
    return float4((id&1)?3:-1,(id&2)?3:-1,0,1);
}
Texture2D<float> mask : register(t0);
float4 coverPS(float4 pos : SV_Position) : SV_Target {
    return float4(color.rgb,color.a*mask.Load(int3(pos.xy,0)));
}
