#pragma once
#include "preview-zone.hpp"
#include <algorithm>
#include <cmath>
namespace DesktopAnimation {
using DesktopPreview::Rect;
struct Frame { Rect box; double opacity; bool settled; };
struct Transition { Rect from,to; double fromOpacity,toOpacity,start,duration; };
inline bool same(const Rect& a,const Rect& b) {
    return a.x==b.x && a.y==b.y && a.w==b.w && a.h==b.h;
}
inline double mix(double a,double b,double t) { return a+(b-a)*t; }
inline Frame sample(const Transition& t,double now) {
    const double progress=t.duration<=0?1:std::clamp((now-t.start)/t.duration,0.,1.);
    if(progress>=1) return {t.to,t.toOpacity,true};
    const double rest=1-progress;
    const double eased=1-rest*rest*rest;
    return {{mix(t.from.x,t.to.x,eased),mix(t.from.y,t.to.y,eased),mix(t.from.w,t.to.w,eased),mix(t.from.h,t.to.h,eased)},
        std::clamp(mix(t.fromOpacity,t.toOpacity,eased),0.,1.),false};
}
inline Transition enter(Rect r,double now) { return {r,r,0.,1.,now,160.}; }
inline Transition retarget(Frame f,Rect r,double now) { return {f.box,r,f.opacity,1.,now,160.}; }
inline Transition leave(Frame f,double now) { return {f.box,f.box,f.opacity,0.,now,100.}; }
}
