#pragma once
#include <string>
#include <vector>
#include <cwctype>
#include <algorithm>
#include <cstddef>

namespace dnd {
constexpr size_t MaxCount = 4096;
constexpr size_t MaxUnits = 8 * 1024 * 1024 / 2;
constexpr size_t MaxPending = MaxUnits * 4;
constexpr size_t MaxEvents = 500;

enum class Kind { unknown, file, directory };
struct Path { std::wstring name; bool directory; };
struct Packet {
    std::vector<Path> paths;
    size_t received = 0, units = 0;
};
inline bool validSuffix(const std::wstring& s) {
    return s.size() > 1 && s.front()==L'.' && s.back()!=L'.' &&
        !std::iswspace(s.back()) && s.find(L"..")==s.npos &&
        s.find_first_of(L"/\\*?") == s.npos && s.find(L'\0') == s.npos;
}
#ifdef _WIN32
bool same(const wchar_t* a, const wchar_t* b, size_t n) noexcept;
#else
inline bool same(const wchar_t* a, const wchar_t* b, size_t n) noexcept {
    for (size_t i=0; i<n; ++i) if (std::towupper(a[i])!=std::towupper(b[i])) return false;
    return true;
}
#endif
struct Filter {
    bool all = true, directories = false, multiple = true;
    std::vector<std::wstring> suffixes;

    bool add(std::wstring text) {
        if (!validSuffix(text)) return false;
        for (auto& s : suffixes)
            if (s.size()==text.size() && same(text.data(),s.data(),s.size())) return true;
        suffixes.push_back(std::move(text));
        return true;
    }
    bool matches(const std::wstring& path) const noexcept {
        if (all) return true;
        const size_t start = path.find_last_of(L"/\\")+1;
        for (auto& s : suffixes)
            if (path.size()-start > s.size() &&
                same(path.data()+path.size()-s.size(),s.data(),s.size())) return true;
        return false;
    }
    template<class Classify>
    void append(Packet& packet, std::wstring path, Classify classify) const {
        const bool ok = matches(path);
        if (!ok && !directories) return;
        const Kind kind = classify(path);
        if (kind==Kind::unknown || (kind==Kind::directory ? !directories : !ok)) return;
        packet.units += path.size()+1;
        packet.paths.push_back({std::move(path),kind==Kind::directory});
    }
};
}
