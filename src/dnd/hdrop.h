#pragma once
#ifdef _WIN32
#include "filter.h"
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>

namespace dnd {
struct Locked {
    HGLOBAL handle;
    const unsigned char* data;
    explicit Locked(HGLOBAL h) : handle(h), data(static_cast<const unsigned char*>(GlobalLock(h))) {}
    ~Locked() { if (data) GlobalUnlock(handle); }
};
static bool absolute(const std::wstring& path) {
    return path.size()>2 && ((path[0]==L'\\' && path[1]==L'\\') ||
        (path[1]==L':' && (path[2]==L'\\' || path[2]==L'/') &&
         ((path[0]>=L'a' && path[0]<=L'z') || (path[0]>=L'A' && path[0]<=L'Z'))));
}
// Validate the entire double-NUL list within GlobalSize before calling shell
// helpers. CF_HDROP also permits legacy ANSI DROPFILES. Count converted units
// separately for those lists, never use MAX_PATH as a destination buffer.
template<class Char>
static const char* inspect(const Char* p,size_t available,size_t& count,size_t& longest) {
    size_t i=0;
    while (i<available && p[i]) {
        const auto first=i;
        if (++count>MaxCount) return "limit";
        while (i<available && p[i]) {
            if (++i > MaxUnits*(sizeof(Char)==1?4:1)) return "limit";
        }
        if (i-first>longest) longest=i-first;
        if (i>=available) return "data_error";
        ++i;
        if (sizeof(Char)==2 && i>MaxUnits) return "limit";
    }
    return count && i<available ? nullptr : "data_error";
}
// Shell queries by index scan the prefix of a DROPFILES list. For large
// lists, reuse a private, single-entry HDROP to keep the total cost linear.
// Only the scratch allocation belongs to us. The original medium belongs to OLE.
struct SingleName {
    HGLOBAL storage=nullptr;
    SingleName()=default;
    SingleName(const SingleName&)=delete;
    SingleName& operator=(const SingleName&)=delete;
    ~SingleName() { if (storage) GlobalFree(storage); }
    bool prepare(size_t longest,BOOL wide) {
        const size_t unit=wide ? sizeof(wchar_t) : 1;
        storage=GlobalAlloc(GPTR,sizeof(DROPFILES)+(longest+2)*unit);
        if (!storage) return false;
        auto* header=static_cast<DROPFILES*>(storage);
        header->pFiles=sizeof(DROPFILES);
        header->fWide=wide;
        return true;
    }
    template<class Char>
    void advance(const Char*& next) {
        auto n=std::char_traits<Char>::length(next)+1;
        auto* entry=reinterpret_cast<Char*>(static_cast<DROPFILES*>(storage)+1);
        memcpy(entry,next,n*sizeof(Char));
        entry[n]=0;
        next+=n;
    }
};

template<class Classifier>
static const char* decode(HGLOBAL h,const Filter& rule,Packet& batch,Classifier classifier) {
    const auto size=GlobalSize(h);
    if (size<sizeof(DROPFILES)+2) return "data_error";
    Locked block(h);
    if (!block.data) return "data_error";
    DROPFILES header{};
    memcpy(&header,block.data,sizeof(header));
    if (header.pFiles<sizeof(header) || header.pFiles>=size) return "data_error";
    const auto* start=block.data+header.pFiles;
    size_t bytes=size-header.pFiles;
    if (header.fWide && (header.pFiles%sizeof(wchar_t))) return "data_error";
    const auto* wide=reinterpret_cast<const wchar_t*>(start);
    size_t longest=0;
    const char* bad=header.fWide ? inspect(wide,bytes/2,batch.received,longest) :
                                 inspect(start,bytes,batch.received,longest);
    if (bad) return bad;
    if (!rule.multiple && batch.received>1) return "multiple";
    HDROP drop=reinterpret_cast<HDROP>(h);
    if (DragQueryFileW(drop,0xffffffff,nullptr,0)!=batch.received) return "data_error";
    batch.paths.reserve(batch.received);
    SingleName scratch;
    auto* narrow=reinterpret_cast<const char*>(start);
    if (batch.received>32) {
        if (!scratch.prepare(longest,header.fWide)) return "data_error";
        drop=reinterpret_cast<HDROP>(scratch.storage);
    }
    size_t units=0;
    for (UINT i=0;i<batch.received;++i) {
        if (scratch.storage) {
            if (header.fWide) scratch.advance(wide);
            else scratch.advance(narrow);
        }
        const UINT index=scratch.storage ? 0 : i;
        const UINT length=DragQueryFileW(drop,index,nullptr,0);
        if (!length) return "data_error";
        if (size_t(length)>=MaxUnits-units) return "limit";
        std::wstring name(size_t(length)+1,L'\0');
        if (DragQueryFileW(drop,index,name.data(),length+1)!=length) return "data_error";
        name.resize(length);
        units+=name.size()+1;
        if (units>MaxUnits) return "limit";
        if (!absolute(name)) return "data_error";
        rule.append(batch,std::move(name),classifier);
    }
    return batch.paths.empty() ? "filter" : nullptr;
}
}
#endif
