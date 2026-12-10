#pragma once
#include <array>
#include <cstddef>
#include <string_view>
#include <string>
namespace Life {
// Exclusion policy, not an application allowlist. Case is preserved for identity.
inline std::string asciiLower(std::string_view s){
    std::string out(s);for(char& c:out)if(c>='A'&&c<='Z')c=static_cast<char>(c-'A'+'a');return out;
}
inline bool supportedClass(std::string_view cls){
    if(cls.empty()||cls.size()>512||cls.front()==' '||cls.back()==' ')return false;
    for(unsigned char c:cls)if(c<32||c==127)return false;
    const auto c=asciiLower(cls);
    return !(c=="gamescope"||c=="steam_proton"||c=="plasmashell"||c=="org.kde.plasmashell"||
        c.starts_with("steam_app_")||c.ends_with(".exe")||c.find("quickshell")!=std::string::npos||c.find("xdg-desktop-portal")!=std::string::npos);
}
inline bool supportedTitle(std::string_view title){
    if(title.find_first_not_of(" \t\r\n\v\f")==std::string_view::npos)return false;
    const auto t=asciiLower(title);
    return t.find("picture-in-picture")==std::string::npos&&t.find("picture in picture")==std::string::npos&&t.find("picture_in_picture")==std::string::npos;
}
inline bool sameSupportedClass(std::string_view registered,std::string_view actual){return supportedClass(registered)&&registered==actual;}

enum class Reason { Keep, Incomplete, Missing, Identity, State, Workspace, Memory, Geometry };
struct MemberState { bool found=true,identity=true,eligible=true,locationKnown=true,location=true,memoryKnown=true,memory=true,geometryKnown=true,geometry=true; };
inline constexpr Reason decide(const MemberState& s){
    if(!s.found)return Reason::Missing;
    if(!s.identity)return Reason::Identity;
    if(!s.eligible)return Reason::State;
    if(s.locationKnown&&!s.location)return Reason::Workspace;
    if(s.memoryKnown&&!s.memory)return Reason::Memory;
    if(s.geometryKnown&&!s.geometry)return Reason::Geometry;
    return Reason::Keep;
}
inline constexpr int count(std::string_view layout){return layout=="two-columns"?2:layout=="three-columns"||layout=="main-plus-two"?3:layout=="grid-2x2"?4:0;}
inline constexpr Reason group(int expected,int actual,const std::array<MemberState,4>& members){
    if(expected<2||expected>4||actual!=expected)return Reason::Incomplete;
    for(int i=0;i<actual;++i)if(auto r=decide(members[i]);r!=Reason::Keep)return r;
    return Reason::Keep;
}
inline constexpr const char* label(Reason r){switch(r){
    case Reason::Incomplete:return "incomplete";case Reason::Missing:return "missing";case Reason::Identity:return "identity";
    case Reason::State:return "state";case Reason::Workspace:return "workspace";case Reason::Memory:return "snap-memory";
    case Reason::Geometry:return "geometry";default:return "keep";
}}
}
