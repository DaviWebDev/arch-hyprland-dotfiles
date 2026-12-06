#pragma once
#include <algorithm>
#include <array>
#include <optional>
#include <cmath>
namespace Split {
struct Bounds {int lo, hi;};
// Right edge of left client; right client begins gap pixels later.
inline std::optional<Bounds> limits(int left,int right,int gap,int minL,int maxL,int minR,int maxR){
    if(right<=left || gap<0 || minL<=0 || minR<=0 || maxL<minL || maxR<minR) return {};
    const int lo=std::max(left+minL,right-gap-maxR), hi=std::min(left+maxL,right-gap-minR);
    if(lo>hi) return {};
    return Bounds{lo,hi};
}
// A quarter of the usable width shared by the two clients (excluding the gap).
// If a hard client maximum makes the preferred ratio impossible, native limits win.
inline std::optional<Bounds> proportionalLimits(int left,int right,int gap,int minL,int maxL,int minR,int maxR){
    auto native=limits(left,right,gap,minL,maxL,minR,maxR);
    if(!native) return {};
    const int total=right-left-gap;
    const int floor=(total+3)/4;
    auto preferred=limits(left,right,gap,std::max(minL,floor),maxL,std::max(minR,floor),maxR);
    return preferred ? preferred : native;
}
inline bool inner(double x,double y,int edge,int top,int bottom){
    return std::isfinite(x)&&std::isfinite(y)&&std::abs(x-edge)<=24&&y>=top+64&&y<=bottom-64;
}
// A native resize leaves at least one edge on each axis anchored.
// Reject a displaced/stale client or an excessively large first sample.
inline std::optional<double> edgeDelta(double start,double end,double nowStart,double nowEnd){
    const double a=nowStart-start,b=nowEnd-end;
    if(!std::isfinite(a)||!std::isfinite(b)||std::max(std::abs(a),std::abs(b))>120) return {};
    if(std::abs(a)>4&&std::abs(b)>4) return {};
    return std::abs(a)>std::abs(b)?a:b;
}
inline bool outer(double cursorX,double cursorY,double x,double y,double w,double h,int bar,
                  double nx,double ny,double nw,double nh,bool rightColumn){
    auto dx=edgeDelta(x,x+w,nx,nx+nw),dy=edgeDelta(y,y+h,ny,ny+nh);
    if(!dx||!dy||!std::isfinite(cursorX)||!std::isfinite(cursorY)||w<=0||h<=0||nw<=0||nh<=0||bar<0) return false;
    const double px=cursorX-*dx,py=cursorY-*dy;
    if(px<x-24||px>x+w+24||py<y-bar-24||py>y+h+24) return false;
    const double exterior=rightColumn?x+w:x, interior=rightColumn?x:x+w;
    const bool side=std::abs(px-exterior)<=24;
    const bool top=std::abs(py-(y-bar))<=24||std::abs(py-y)<=24;
    const bool bottom=std::abs(py-(y+h))<=24;
    const bool innerCorner=std::abs(px-interior)<=24&&(py<y+64||py>y+h-64);
    return side||top||bottom||innerCorner;
}
inline int clamp(double desired,Bounds b){return std::clamp(static_cast<int>(std::round(desired)),b.lo,b.hi);}
struct Column {double x,y,w,h;int bar;};
inline bool fullColumns(const std::array<Column,3>& c,int count,double x,double y,double w,double h){
    if(count!=2&&count!=3)return false;
    if(std::abs(c[0].x-x-2)>2||std::abs(c[count-1].x+c[count-1].w-x-w+2)>3)return false;
    for(int i=0;i<count;++i){const auto& b=c[i];if(!std::isfinite(b.x)||!std::isfinite(b.y)||!std::isfinite(b.w)||!std::isfinite(b.h)||b.w<200||b.h<200||std::abs(b.y-b.bar-y-2)>2||std::abs(b.y+b.h-y-h+2)>8)return false;
        if(i){const double gap=b.x-c[i-1].x-c[i-1].w;if(gap<1||gap>8)return false;}}
    return true;
}
enum class GrabKind {None,Internal,Locked};
struct Grab {GrabKind kind=GrabKind::None;int pair=0;double initialX=0;};
inline Grab chooseEdge(Column orig,Column now,int driver,int count,double x,double y){
    if(count<2||count>3||driver<0||driver>=count)return {};
    // Try only sides adjacent to a member. The opposite edge must stay anchored.
    for(bool left:{true,false}){if((left&&driver==0)||(!left&&driver==count-1))continue;
        const double edge=left?orig.x:orig.x+orig.w,moved=left?now.x:now.x+now.w;
        const double ix=x-(moved-edge),iy=y-(now.y-orig.y);
        if(inner(ix,iy,static_cast<int>(edge),static_cast<int>(orig.y),static_cast<int>(orig.y+orig.h))&&std::abs(moved-edge)<=120&&std::abs(now.y-orig.y)<=24&&std::abs(now.h-orig.h)<=24&&std::abs((left?now.x+now.w:now.x)-(left?orig.x+orig.w:orig.x))<=4)return {GrabKind::Internal,left?driver-1:driver,ix};
    }
    auto lock=[&](bool right){return outer(x,y,orig.x,orig.y,orig.w,orig.h,orig.bar,now.x,now.y,now.w,now.h,right);};
    if((driver==0&&lock(false))||(driver==count-1&&lock(true))||(driver>0&&driver<count-1&&(lock(false)||lock(true))))return {GrabKind::Locked,0,0};
    return {};
}
inline std::optional<Bounds> groupLimits(int left,int right,int gap,int total,int minL,int maxL,int minR,int maxR){
    if(total<=0||total<right-left-gap)return {};
    auto native=limits(left,right,gap,minL,maxL,minR,maxR);if(!native)return {};
    const int floor=(total+4)/5;
    auto preferred=limits(left,right,gap,std::max(minL,floor),maxL,std::max(minR,floor),maxR);
    return preferred?preferred:native;
}


// Three slots: full-height left, top-right, bottom-right. Geometry uses outer boxes.
struct Tile {double x,y,w,h;int bar;};
inline Tile outerTile(Column c){return {c.x,c.y-c.bar,c.w,c.h+c.bar,c.bar};}
inline bool fullMain(const std::array<Tile,3>& t,double x,double y,double w,double h){
 for(auto b:t)if(!std::isfinite(b.x)||!std::isfinite(b.y)||!std::isfinite(b.w)||!std::isfinite(b.h)||b.w<200||b.h-b.bar<200||b.bar<0||b.bar>256)return false;
 const auto& l=t[0];const auto& u=t[1];const auto& d=t[2];auto near=[](double a,double b,double tol){return std::abs(a-b)<=tol;};
 const double gx=u.x-l.x-l.w,gy=d.y-u.y-u.h;
 return near(l.x,x+2,2)&&near(l.y,y+2,2)&&near(u.y,y+2,2)&&near(l.y+l.h,y+h-2,8)&&near(d.y+d.h,y+h-2,8)&&near(u.x+u.w,x+w-2,3)&&near(d.x,u.x,2)&&near(d.w,u.w,3)&&gx>=1&&gx<=8&&gy>=1&&gy<=8;
}
enum class MainAxis {None,Locked,X,Y};
struct MainGrab {MainAxis axis=MainAxis::None;double initial=0;};
inline MainGrab mainGrab(Tile o,Tile n,int driver,double x,double y){
 if(driver<0||driver>2||!std::isfinite(x)||!std::isfinite(y))return {};
 auto dx=edgeDelta(o.x,o.x+o.w,n.x,n.x+n.w),dy=edgeDelta(o.y,o.y+o.h,n.y,n.y+n.h);
 if(!dx||!dy)return {};
 const double px=x-*dx,py=y-*dy;
 const bool left=std::abs(px-o.x)<=24,right=std::abs(px-o.x-o.w)<=24;
 const bool top=std::abs(py-o.y)<=24||std::abs(py-o.y-o.bar)<=24,bottom=std::abs(py-o.y-o.h)<=24;
 const bool middleY=py>=o.y+o.bar+64&&py<=o.y+o.h-64,middleX=px>=o.x+64&&px<=o.x+o.w-64;
 if(middleY&&((driver==0&&right&&std::abs(n.x-o.x)<=4)||(driver!=0&&left&&std::abs(n.x+n.w-o.x-o.w)<=4))&&std::abs(n.y-o.y)<=24&&std::abs(n.h-o.h)<=24)return {MainAxis::X,px};
 if(middleX&&((driver==1&&bottom&&std::abs(n.y-o.y)<=4)||(driver==2&&top&&std::abs(n.y+n.h-o.y-o.h)<=4))&&std::abs(n.x-o.x)<=24&&std::abs(n.w-o.w)<=24)return {MainAxis::Y,py};
 if(px>=o.x-24&&px<=o.x+o.w+24&&py>=o.y-24&&py<=o.y+o.h+24&&(left||right||top||bottom))return {MainAxis::Locked,0};
 return {};
}
inline std::array<Tile,3> mainBoxes(std::array<Tile,3> t,MainAxis axis,int split,int gap,int end){
 if(axis==MainAxis::X){t[0].w=split-t[0].x;for(int i=1;i<3;++i){t[i].x=split+gap;t[i].w=end-t[i].x;}}
 if(axis==MainAxis::Y){t[1].h=split-t[1].y;t[2].y=split+gap;t[2].h=end-t[2].y;}
 return t;
}
inline std::optional<Bounds> mainWidthLimits(int left,int right,int gap,const std::array<int,3>& mins,const std::array<int,3>& maxs){
 return proportionalLimits(left,right,gap,mins[0],maxs[0],std::max(mins[1],mins[2]),std::min(maxs[1],maxs[2]));
}

// Grid slots are row-major: top-left, top-right, bottom-left, bottom-right.
inline bool fullGrid(const std::array<Tile,4>& t,double x,double y,double w,double h){
 for(auto b:t)if(!std::isfinite(b.x)||!std::isfinite(b.y)||!std::isfinite(b.w)||!std::isfinite(b.h)||b.w<200||b.h-b.bar<200||b.bar<0||b.bar>256)return false;
 auto near=[](double a,double b,double tol){return std::abs(a-b)<=tol;};
 for(int i=0;i<4;++i){const auto& b=t[i];const auto& c=t[i%2];const auto& r=t[(i/2)*2];
  if(!near(b.x,c.x,2)||!near(b.x+b.w,c.x+c.w,3)||!near(b.y,r.y,2)||!near(b.y+b.h,r.y+r.h,3))return false;
  if(i%2==0&&!near(b.x,x+2,2))return false;
  if(i%2==1&&!near(b.x+b.w,x+w-2,3))return false;
  if(i<2&&!near(b.y,y+2,2))return false;
  if(i>=2&&!near(b.y+b.h,y+h-2,8))return false;
 }
 for(int i:{0,2}){double g=t[i+1].x-t[i].x-t[i].w;if(g<1||g>8)return false;}
 for(int i:{0,1}){double g=t[i+2].y-t[i].y-t[i].h;if(g<1||g>8)return false;}
 return true;
}
inline MainGrab gridGrab(Tile o,Tile n,int driver,double x,double y){
 if(driver<0||driver>3||!std::isfinite(x)||!std::isfinite(y))return {};
 auto dx=edgeDelta(o.x,o.x+o.w,n.x,n.x+n.w),dy=edgeDelta(o.y,o.y+o.h,n.y,n.y+n.h);
 if(!dx||!dy)return {};
 const double px=x-*dx,py=y-*dy;
 const bool left=std::abs(px-o.x)<=24,right=std::abs(px-o.x-o.w)<=24;
 const bool top=std::abs(py-o.y)<=24||std::abs(py-o.y-o.bar)<=24,bottom=std::abs(py-o.y-o.h)<=24;
 const bool middleY=py>=o.y+o.bar+64&&py<=o.y+o.h-64,middleX=px>=o.x+64&&px<=o.x+o.w-64;
 if(middleY&&((driver%2==0&&right&&std::abs(n.x-o.x)<=4)||(driver%2==1&&left&&std::abs(n.x+n.w-o.x-o.w)<=4))&&std::abs(n.y-o.y)<=24&&std::abs(n.h-o.h)<=24)return {MainAxis::X,px};
 if(middleX&&((driver<2&&bottom&&std::abs(n.y-o.y)<=4)||(driver>=2&&top&&std::abs(n.y+n.h-o.y-o.h)<=4))&&std::abs(n.x-o.x)<=24&&std::abs(n.w-o.w)<=24)return {MainAxis::Y,py};
 if(px>=o.x-24&&px<=o.x+o.w+24&&py>=o.y-24&&py<=o.y+o.h+24&&(left||right||top||bottom))return {MainAxis::Locked,0};
 return {};
}
inline std::array<Tile,4> gridBoxes(std::array<Tile,4> t,MainAxis axis,int split,int gap,int end){
 for(int i=0;i<4;++i){auto& b=t[i];if(axis==MainAxis::X){if(i%2==0)b.w=split-b.x;else{b.x=split+gap;b.w=end-b.x;}}
 if(axis==MainAxis::Y){if(i<2)b.h=split-b.y;else{b.y=split+gap;b.h=end-b.y;}}}
 return t;
}
inline bool gridFirst(MainAxis axis,int i){return axis==MainAxis::X?i%2==0:i<2;}
inline std::optional<Bounds> gridLimits(MainAxis axis,int left,int right,int gap,const std::array<int,4>& mins,const std::array<int,4>& maxs){
 if(axis!=MainAxis::X&&axis!=MainAxis::Y)return {};
 int mn[2]={0,0},mx[2]={65535,65535};
 for(int i=0;i<4;++i){int j=gridFirst(axis,i)?0:1;mn[j]=std::max(mn[j],mins[i]);mx[j]=std::min(mx[j],maxs[i]);}
 return proportionalLimits(left,right,gap,mn[0],mx[0],mn[1],mx[1]);
}
}
