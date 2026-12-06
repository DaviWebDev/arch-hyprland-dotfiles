#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <optional>
namespace Hud {
struct Ratios {int left,right;};
inline std::optional<Ratios> ratios(double l,double r){
    if(!std::isfinite(l)||!std::isfinite(r)||l<=0||r<=0||!std::isfinite(l+r))return {};
    const int p=std::clamp(static_cast<int>(std::lround(100.*(l/(l+r)))),0,100);
    return Ratios{p,100-p};
}
struct Rect {double x,y,w,h;};
inline std::optional<Rect> badge(double x,double y,double w,double h,double split){
    if(!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(w)||!std::isfinite(h)||!std::isfinite(split)||w<152||h<52)return {};
    return Rect{std::clamp(split-68.,x+8.,x+w-144.),y+(h-36.)/2.,136.,36.};
}
inline double linear(double v){return v<=.04045?v/12.92:std::pow((v+.055)/1.055,2.4);}
inline bool darkText(uint32_t rgb){
    const double lum=.2126*linear(((rgb>>16)&255)/255.)+.7152*linear(((rgb>>8)&255)/255.)+.0722*linear((rgb&255)/255.);
    return lum>=.179;
}
inline std::optional<std::array<int,3>> threeRatios(const std::array<double,3>& w){
    double total=0;for(double v:w){if(!std::isfinite(v)||v<=0)return {};total+=v;}if(!std::isfinite(total))return {};
    std::array<int,3> p{};std::array<double,3> rem{};int sum=0;
    for(int i=0;i<3;++i){const double q=100*(w[i]/total);p[i]=static_cast<int>(std::floor(q));rem[i]=q-p[i];sum+=p[i];}
    if(sum>100||sum<97)return {};
    for(int i=sum;i<100;++i){auto it=std::max_element(rem.begin(),rem.end());++p[it-rem.begin()];*it=-1.;}return p;
}
inline std::optional<Rect> badgeSized(double x,double y,double w,double h,double split,double width){
    if(!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(w)||!std::isfinite(h)||!std::isfinite(split)||!std::isfinite(width)||width<136||w<width+16||h<52)return {};
    return Rect{std::clamp(split-width/2.,x+8.,x+w-width-8.),y+(h-36.)/2.,width,36.};
}


inline std::optional<Rect> rowBadge(double x,double y,double w,double h,double split,double cx){
 if(!std::isfinite(x)||!std::isfinite(y)||!std::isfinite(w)||!std::isfinite(h)||!std::isfinite(split)||!std::isfinite(cx)||w<88||h<88)return {};
 return Rect{std::clamp(cx-36.,x+8.,x+w-80.),std::clamp(split-36.,y+8.,y+h-80.),72.,72.};
}

// Logical separator for a stacked percentage badge; leave 14px padding on each side.
inline std::optional<Rect> rowSeparator(Rect b){
 if(!std::isfinite(b.x)||!std::isfinite(b.y)||!std::isfinite(b.w)||!std::isfinite(b.h)||b.w<40||b.h<40)return {};
 return Rect{b.x+14,b.y+(b.h-1)/2,b.w-28,1};
}
}
