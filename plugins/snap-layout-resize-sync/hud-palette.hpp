#pragma once
#include <optional>
#include <string_view>
#include <cstdint>
#include <cctype>
namespace DesktopTheme {
// The End4-pC generator emits a flat object of named #RRGGBB colors.
// Reject incomplete or unexpected objects; never interpret arbitrary JSON as a palette.
inline std::optional<uint32_t> rgb(std::string_view s) {
    if(s.size()!=7 || s[0]!='#') return {};
    uint32_t result=0;
    for(char c:s.substr(1)) {
        unsigned n;
        if(c>='0' && c<='9') n=c-'0';
        else if(c>='a' && c<='f') n=c-'a'+10;
        else if(c>='A' && c<='F') n=c-'A'+10;
        else return {};
        result=(result<<4)|n;
    }
    return result;
}
inline std::optional<uint32_t> primary(std::string_view s) {
    size_t i=0;
    const auto ws=[&]{ while(i<s.size() && (s[i]==' '||s[i]=='\t'||s[i]=='\r'||s[i]=='\n')) ++i; };
    const auto take=[&](char c){ ws(); if(i>=s.size() || s[i]!=c) return false; ++i; return true; };
    const auto quoted=[&]() -> std::optional<std::string_view> {
        if(!take('"')) return {};
        const auto start=i;
        while(i<s.size() && s[i]!='"') {
            if(s[i]=='\\' || static_cast<unsigned char>(s[i])<32) return {};
            ++i;
        }
        if(i>=s.size()) return {};
        const auto v=s.substr(start,i-start); ++i; return v;
    };
    if(!take('{')) return {};
    std::optional<uint32_t> result;
    for(;;) {
        const auto k=quoted(); if(!k || k->empty() || !take(':')) return {};
        const auto v=quoted(); if(!v) return {};
        const auto color=rgb(*v); if(!color) return {};
        if(*k=="primary") { if(result) return {}; result=color; }
        if(take('}')) { ws(); return i==s.size()?result:std::nullopt; }
        if(!take(',')) return {};
    }
}
}
