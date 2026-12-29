// Standalone classification test and synthetic benchmark. Excludes OLE and
// filesystem calls. Real end-to-end Drop is measured by bench.py separately.
#include "../../src/dnd/filter.h"
#include <cassert>
#include <chrono>
#include <iostream>
#ifdef _WIN32
#include "../../src/dnd/hdrop.h"
bool dnd::same(const wchar_t* a,const wchar_t* b,size_t n) noexcept {
    return n<=INT_MAX && CompareStringOrdinal(a,int(n),b,int(n),TRUE)==CSTR_EQUAL;
}
#endif

int main() {
    using namespace dnd;
    Filter filter;
    filter.all=false;
    assert(filter.add(L".CSV") && filter.add(L".csv") && filter.add(L".tar.gz"));
    assert(filter.suffixes.size()==2 && filter.suffixes[0]==L".CSV");
    assert(!filter.add(L"csv") && !filter.add(L".") && !filter.add(L".a..b"));
    assert(!filter.add(L".a/b") && !filter.add(L".a\\b") && !filter.add(L".?"));
    assert(!filter.add(std::wstring(L".a\0b",4)));
    assert(filter.matches(L"C:\\a.csV") && filter.matches(L"\\\\host\\share\\x.tar.Gz"));
    assert(!filter.matches(L"C:\\d\\.csv") && !filter.matches(L"C:\\a.csv.tmp"));
    Packet batch;
    int classified=0;
    auto classify=[&](auto& s) {
        ++classified;
        return s==L"d.csv" ? Kind::directory : s==L"gone.csv" ? Kind::unknown : Kind::file;
    };
    for (auto s: {L"A.CsV",L"b.csv.tmp",L".csv",L"x.tar.gz",L"noext",L"A.CsV",L"d.csv",L"gone.csv"})
        filter.append(batch,s,classify);
    assert(classified==5 && batch.paths.size()==3 && batch.paths[0].name==batch.paths[2].name);
    filter.directories=true;
    filter.append(batch,L"d.csv",classify);
    assert(batch.paths.size()==4 && batch.paths.back().directory);
    std::wstring name=L"C:\\"+std::wstring(121,L'x')+L".cSv";
    assert(name.size()==128);
#ifdef _WIN32
    SingleName source;
    assert(source.prepare((name.size()+1)*1000,TRUE));
    auto* entry=reinterpret_cast<wchar_t*>(static_cast<DROPFILES*>(source.storage)+1);
    for (int i=0;i<1000;++i) {
        memcpy(entry,name.c_str(),(name.size()+1)*2);
        entry+=name.size()+1;
    }
    *entry=0;
#endif
    std::vector<double> samples;
    for (int j=0;j<100;++j) {
        auto begin=std::chrono::steady_clock::now();
        Packet p;
#ifdef _WIN32
        assert(!decode(source.storage,filter,p,classify));
#else
        p.paths.reserve(1000);
        for (int i=0;i<1000;++i) filter.append(p,name,classify);
#endif
        auto end=std::chrono::steady_clock::now();
        assert(p.paths.size()==1000 && p.units==129000);
        samples.push_back(std::chrono::duration<double,std::milli>(end-begin).count());
    }
    std::sort(samples.begin(),samples.end());
    std::cout<<"{\"runs\":100,\"size\":1000,\"length\":128,\"p95_ms\":"<<samples[94]
             <<",\"p50_ms\":"<<samples[49]<<",\"max_ms\":"<<samples.back()<<"}\n";
    return samples[94]>5;
}
