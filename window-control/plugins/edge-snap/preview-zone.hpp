#pragma once
#include <vector>
#include <optional>
#include <cmath>
#include <cstddef>
namespace DesktopPreview {
struct Rect { double x,y,w,h; };
enum class Zone { Top, Left, Right };
struct Hit { std::size_t index; Zone zone; };
inline bool contains(const Rect& r,double x,double y) {
    return r.x<=x && x<r.x+r.w && r.y<=y && y<r.y+r.h;
}
// Match the existing Python drop policy; no corners or internal seams.
inline std::optional<Hit> zone(const std::vector<Rect>& rs,double x,double y) {
    std::optional<std::size_t> idx;
    for(std::size_t i=0;i<rs.size();++i) if(contains(rs[i],x,y)) {
        if(idx) { return {}; }
        idx=i;
    }
    if(!idx) return {};
    const auto i=*idx; const auto r=rs[i];
    bool left=x-r.x<=8, right=r.x+r.w-1-x<=8, top=y-r.y<=8;
    for(std::size_t j=0;j<rs.size();++j) if(i!=j) {
        const auto o=rs[j];
        if(o.y<=y && y<o.y+o.h) {
            if(std::abs(o.x+o.w-r.x)<=2) left=false;
            if(std::abs(r.x+r.w-o.x)<=2) right=false;
        }
        if(o.x<=x && x<o.x+o.w && std::abs(o.y+o.h-r.y)<=2) top=false;
    }
    if(top) return Hit{i,Zone::Top};
    if(left) return Hit{i,Zone::Left};
    if(right) return Hit{i,Zone::Right};
    return {};
}
inline std::optional<Rect> placement(Rect r,Zone z) {
    if(z!=Zone::Top) {
        const auto left=std::floor(r.w/2);
        if(z==Zone::Right) { r.x+=left; r.w-=left; } else r.w=left;
    }
    r.x+=2; r.y+=2; r.w-=4; r.h-=4;
    if(r.w<200 || r.h<200) return {};
    return r;
}
}
