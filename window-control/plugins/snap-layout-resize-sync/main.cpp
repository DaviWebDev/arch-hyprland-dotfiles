// Experimental columns, main-plus-two and grid resize for Hyprland 0.57.2. Native events only.
#if __has_include(<lua.hpp>)
#include <lua.hpp>
#elif __has_include(<luajit-2.1/lua.hpp>)
#include <luajit-2.1/lua.hpp>
#else
#include <lua5.4/lua.hpp>
#endif
#include "split.hpp"
#include "lifecycle.hpp"
#include <hyprland/src/managers/eventLoop/EventLoopManager.hpp>
#include <vector>
#include "hud.hpp"
#include "hud-palette.hpp"
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/render/Texture.hpp>
#include <hyprland/src/render/pass/RectPassElement.hpp>
#include <hyprland/src/render/pass/TexPassElement.hpp>
#include <chrono>
#include <cerrno>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/layout/LayoutManager.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/layout/target/Target.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowMetadata.hpp>
#include <hyprland/src/desktop/view/window/WindowPresentation.hpp>
#include <hyprland/src/desktop/rule/windowRule/WindowRuleApplicator.hpp>
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/managers/fullscreen/FullscreenController.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/workspace/HLWorkspace.hpp>
#include <nlohmann/json.hpp>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <memory>
#include <regex>
#include <string>
#include <stdexcept>
#include <fcntl.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
using Json=nlohmann::json;
static int fd=-1;
static CHyprSignalListener motionListener,endedListener;
static std::string registry;
static bool checked=false,busy=false;
struct File {int fd=-1; ~File(){if(fd>=0) close(fd);} File()=default; File(const File&)=delete; File& operator=(const File&)=delete;};
static void require(bool ok,const char* msg){if(!ok) throw std::runtime_error(msg);}
static bool regular(int f){struct stat s{};return f>=0&&!fstat(f,&s)&&S_ISREG(s.st_mode)&&s.st_uid==getuid();}
static Json readRegistry(){
    File f; f.fd=open(registry.c_str(),O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    require(regular(f.fd),"registry unavailable");
    struct stat st{}; require(!fstat(f.fd,&st)&&st.st_size>0&&st.st_size<=1048576,"registry size");
    std::string s(static_cast<size_t>(st.st_size),'\0'); size_t done=0;
    while(done<s.size()){auto n=read(f.fd,s.data()+done,s.size()-done);require(n>0,"registry read");done+=static_cast<size_t>(n);}
    auto j=Json::parse(s);require(j.at("version")==1&&j.at("groups").is_array()&&j.at("groups").size()<=256,"registry format");return j;
}
static void saveRegistry(const Json& j){
    std::string s=j.dump(2)+"\n";require(s.size()<=1048576,"registry size");
    std::string path=registry+".resize-XXXXXX";File f;f.fd=mkstemp(path.data());require(f.fd>=0,"temp registry");
    try{size_t done=0;while(done<s.size()){auto n=write(f.fd,s.data()+done,s.size()-done);require(n>0,"registry write");done+=static_cast<size_t>(n);}require(!fsync(f.fd),"registry sync");require(!rename(path.c_str(),registry.c_str()),"registry rename");}
    catch(...){unlink(path.c_str());throw;}
}
struct Member {std::string address,stable,tag,cls; int ow=0,oh=0,bar=0,index=0; CBox box;};
struct Active {File lock;Json data;size_t group=0;std::array<Member,4> members;int count=2,pair=0,driver=0;double anchor=0;int left=0,right=0,gap=4,split=0;CBox work;int monitor=0,workspace=0;std::string name;bool touched=false,locked=false,main=false,grid=false;Split::MainAxis axis=Split::MainAxis::None;};
static std::unique_ptr<Active> active;

// HUD is a passive render pass. It never owns input or mutates window state.
struct HudState { PHLMONITORREF monitor; CBox rect; int percent; std::string label; uint32_t color; };
static std::optional<HudState> hud;
static CHyprSignalListener hudListener;
static std::optional<uint32_t> hudPrimary;
static std::chrono::steady_clock::time_point hudNextRead{};
static std::array<SP<Render::ITexture>,101> hudTextures;
static std::array<std::string,101> hudLabels;
static int hudFontSize=0;
static bool hudDarkText=false;
static uint32_t readHudColor(){
    const auto now=std::chrono::steady_clock::now();
    if(now<hudNextRead)return hudPrimary.value_or(0xc0c6d5);
    hudNextRead=now+std::chrono::milliseconds(500);
    const char* state=getenv("XDG_STATE_HOME"),*home=getenv("HOME");
    std::string root;
    if(state&&*state&&state[0]=='/')root=state;
    else if(home&&*home)root=std::string(home)+"/.local/state";
    else return hudPrimary.value_or(0xc0c6d5);
    File f;f.fd=open((root+"/quickshell/user/generated/colors.json").c_str(),O_RDONLY|O_NONBLOCK|O_CLOEXEC);
    if(!regular(f.fd))return hudPrimary.value_or(0xc0c6d5);
    struct stat st{};if(fstat(f.fd,&st)||st.st_size<=0||st.st_size>65536)return hudPrimary.value_or(0xc0c6d5);
    std::string s;char buf[4096];
    for(;;){auto n=read(f.fd,buf,sizeof(buf));if(n<0&&errno==EINTR)continue;if(n<0||s.size()+static_cast<size_t>(n)>65536)return hudPrimary.value_or(0xc0c6d5);if(n==0)break;s.append(buf,static_cast<size_t>(n));}
    if(auto p=DesktopTheme::primary(s))hudPrimary=*p;
    return hudPrimary.value_or(0xc0c6d5);
}
static void damageHud(const CBox& b){if(g_pHyprRenderer)g_pHyprRenderer->damageBox(CBox{b.x-4,b.y-4,b.w+8,b.h+8});}
static void clearHud(){if(!hud)return;const auto b=hud->rect;hud.reset();damageHud(b);}
static void showHud(const Active& a,const std::array<SP<Layout::ITarget>,4>& ts) noexcept {
    try{
        const auto mon=ts[0]->window()->m_monitor.lock();
        std::string label;int key=0;
        if(a.grid){const bool rows=a.axis==Split::MainAxis::Y;const auto p=rows?Hud::ratios(ts[0]->position().h+a.members[0].bar,ts[2]->position().h+a.members[2].bar):Hud::ratios(ts[0]->position().w,ts[1]->position().w);if(!p){clearHud();return;}key=p->left;label=std::to_string(p->left)+(rows?"%\n\n":"%   |   ")+std::to_string(p->right)+"%";}
        else if(a.main){const bool rows=a.axis==Split::MainAxis::Y;const auto p=rows?Hud::ratios(ts[1]->position().h+a.members[1].bar,ts[2]->position().h+a.members[2].bar):Hud::ratios(ts[0]->position().w,ts[1]->position().w);if(!p){clearHud();return;}key=p->left;label=std::to_string(p->left)+(rows?"%\n\n":"%   |   ")+std::to_string(p->right)+"%";}
        else if(a.count==2){const auto p=Hud::ratios(ts[0]->position().w,ts[1]->position().w);if(!p){clearHud();return;}key=p->left;label=std::to_string(p->left)+"%   |   "+std::to_string(p->right)+"%";}
        else {const auto p=Hud::threeRatios({ts[0]->position().w,ts[1]->position().w,ts[2]->position().w});if(!p){clearHud();return;}key=(*p)[a.pair];for(int i=0;i<3;++i){if(i)label+="%   |   ";label+=std::to_string((*p)[i]);}label+="%";}
        const auto b=(a.main||a.grid)&&a.axis==Split::MainAxis::Y?Hud::rowBadge(a.work.x,a.work.y,a.work.w,a.work.h,a.split+a.gap/2.,a.grid?a.work.x+a.work.w/2.:ts[1]->position().x+ts[1]->position().w/2.):Hud::badgeSized(a.work.x,a.work.y,a.work.w,a.work.h,a.split+a.gap/2.,a.main||a.grid||a.count==2?136.:194.);
        if(!mon||!mon->m_enabled||!b){clearHud();return;}
        const auto color=readHudColor();CBox next{b->x,b->y,b->w,b->h};
        if(hud&&hud->monitor.lock()==mon&&hud->rect.x==next.x&&hud->rect.y==next.y&&hud->rect.w==next.w&&hud->rect.h==next.h&&hud->label==label&&hud->color==color)return;
        clearHud();hud=HudState{mon,next,key,label,color};damageHud(next);
    }catch(...){try{clearHud();}catch(...){} }
}
static void renderHud(const Event::SRenderStageEvent& event) noexcept {
    try{
        if(!hud||event.stage!=RENDER_POST_WINDOWS||!event.context||!event.monitor||hud->monitor.lock()!=event.monitor||!g_pHyprRenderer)return;
        const double scale=event.monitor->m_scale;if(!std::isfinite(scale)||scale<=0||scale>8)return;
        auto b=hud->rect;b.translate(-event.monitor->m_position).scale(scale).round();
        const int font=std::max(1,static_cast<int>(std::lround(12*scale)));
        const bool dark=Hud::darkText(hud->color);
        if(hudFontSize!=font||hudDarkText!=dark){for(auto& tex:hudTextures)tex.reset();hudFontSize=font;hudDarkText=dark;}
        auto& tex=hudTextures.at(hud->percent);
        if(!tex||hudLabels.at(hud->percent)!=hud->label){tex.reset();hudLabels.at(hud->percent)=hud->label;
            tex=g_pHyprRenderer->renderText(hud->label,dark?CHyprColor{0.F,0.F,0.F,1.F}:CHyprColor{1.F,1.F,1.F,1.F},font,false,"",0,600);}
        if(!tex||tex->m_size.x<=0||tex->m_size.y<=0)return;
        auto& ctx=event.context->get();const auto rgb=hud->color;
        CRectPassElement::SRectData back;back.box=b;back.round=std::max(1,static_cast<int>(std::lround(9*scale)));
        back.color=CHyprColor{static_cast<float>((rgb>>16)&255)/255.F,static_cast<float>((rgb>>8)&255)/255.F,static_cast<float>(rgb&255)/255.F,1.F};
        Render::IHyprRenderer::addPassElement(ctx,makeUnique<CRectPassElement>(back));
        if(hud->label.find('\n')!=std::string::npos){
            const auto& r=hud->rect;if(auto line=Hud::rowSeparator({r.x,r.y,r.w,r.h})){
                CRectPassElement::SRectData sep;sep.box=CBox{line->x,line->y,line->w,line->h};sep.box.translate(-event.monitor->m_position).scale(scale).round();
                sep.box.h=std::max(1.,static_cast<double>(sep.box.h));sep.color=dark?CHyprColor{0.F,0.F,0.F,.30F}:CHyprColor{1.F,1.F,1.F,.30F};
                Render::IHyprRenderer::addPassElement(ctx,makeUnique<CRectPassElement>(sep));
            }
        }
        const double f=std::min({1.,(b.w-12*scale)/tex->m_size.x,(b.h-8*scale)/tex->m_size.y});
        if(f<=0)return;
        const double tw=tex->m_size.x*f,th=tex->m_size.y*f;
        CTexPassElement::SRenderData data;data.tex=tex;data.box=CBox{b.x+(b.w-tw)/2.,b.y+(b.h-th)/2.,tw,th};data.box.round();
        Render::IHyprRenderer::addPassElement(ctx,makeUnique<CTexPassElement>(std::move(data)));
    }catch(...){/* Visual failures must never interrupt the resize engine. */}
}

static std::string address(const PHLWINDOW& w){char out[32];snprintf(out,sizeof(out),"0x%llx",static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(w.get())));return out;}
static std::string stable(const PHLWINDOW& w){char out[32];snprintf(out,sizeof(out),"%llx",static_cast<unsigned long long>(w->metadata().stableID()));return out;}

static bool compatibleWindow(const PHLWINDOW& w){
    return w && Life::supportedClass(w->metadata().appID()) &&
           (!w->backend().isX11() || !w->backend().traits().overrideRedirect);
}
static int describeTarget(lua_State* L){
    const char* addr=luaL_checkstring(L,1);
    const char* sid=luaL_checkstring(L,2);
    try {
        for(const auto& w:Desktop::windowState()->windows()){
            if(!w || address(w)!=addr || stable(w)!=sid || !compatibleWindow(w)) continue;
            const auto t=w->layoutTarget();
            if(!t || !t->floating() || !w->m_ruleApplicator || w->m_ruleApplicator->keepAspectRatio().valueOrDefault()) break;
            const auto mn=t->minSize().value_or(Vector2D{1,1});
            const auto mx=t->maxSize().value_or(Vector2D{32768,32768});
            Json info={{"min",{mn.x,mn.y}},{"max",{mx.x,mx.y}}};
            if(w->backend().isX11()) info["xid"]=static_cast<uint32_t>(w->backend().clientID().id);
            const auto out=info.dump();lua_pushlstring(L,out.data(),out.size());return 1;
        }
    }catch(...){}
    lua_pushnil(L);return 1;
}

static std::string tag(const PHLWINDOW& w){std::string result;for(const auto& t:w->m_ruleApplicator->m_tagKeeper.getTags()){if(t.starts_with("desktop-v5-max_"))throw std::runtime_error("maximized");if(t.starts_with("desktop-v53-snap_")){require(result.empty(),"ambiguous tag");result=t;}}return result;}
static CBox box(const Json& j){int x=j.at("x").get<int>(),y=j.at("y").get<int>(),w=j.at("w").get<int>(),h=j.at("h").get<int>();require(w>=200&&h>=200&&w<=32768&&h<=32768&&std::abs(static_cast<double>(x))<100000&&std::abs(static_cast<double>(y))<100000,"invalid box");return {static_cast<double>(x),static_cast<double>(y),static_cast<double>(w),static_cast<double>(h)};}
static bool fits(const CBox& a,const CBox& b){return std::abs(a.x-b.x)<=2&&std::abs(a.y-b.y)<=2&&std::abs(a.w-b.w)<=3&&std::abs(a.h-b.h)<=8;}
static Json jsonBox(const CBox& b){return {{"x",std::lround(b.x)},{"y",std::lround(b.y)},{"w",std::lround(b.w)},{"h",std::lround(b.h)}};}
static Member parseMember(const Json& j,int index){Member m; m.address=j.at("address").get<std::string>();m.stable=j.at("stable_id").get<std::string>();m.tag=j.at("tag").get<std::string>();m.cls=j.at("class").get<std::string>();m.index=index;m.bar=j.at("titlebar").get<int>();m.box=box(j.at("client"));m.ow=j.at("original").at(0).get<int>();m.oh=j.at("original").at(1).get<int>();
    static const std::regex ident("0x[0-9a-f]{1,16}"),sid("[0-9a-f]{1,16}"),memory("desktop-v53-snap_([0-9]{1,5})_([0-9]{1,5})_([0-9]{1,5})_([0-9]{1,5})");std::smatch match;
    require(Life::supportedClass(m.cls)&&std::regex_match(m.address,ident)&&std::regex_match(m.stable,sid)&&std::regex_match(m.tag,match,memory)&&m.bar>=0&&m.bar<=256&&m.ow>0&&m.ow<=65535&&m.oh>0&&m.oh<=65535,"unsupported member");
    require(std::stoi(match[1])==m.ow&&std::stoi(match[2])==m.oh&&std::abs(std::stoi(match[3])-m.box.w)<=3&&std::abs(std::stoi(match[4])-m.box.h)<=8,"memory mismatch");return m;}
static SP<Layout::ITarget> target(const Active& a,const Member& m){
    for(const auto& w:Desktop::windowState()->windows()){
        if(!w||address(w)!=m.address||stable(w)!=m.stable)continue;
        require(w->mapped()&&!w->isHidden()&&w->m_workspace&&!w->onSpecialWorkspace()&&!(w->m_state & Desktop::View::WINDOW_STATE_PINNED)&&w->m_ruleApplicator,"window unavailable");
        const auto modes=Fullscreen::controller()->getFullscreenModes(w);require(static_cast<int>(modes.internal)==0&&static_cast<int>(modes.client)==0&&compatibleWindow(w)&&Life::supportedTitle(w->metadata().title())&&m.cls==w->metadata().appID()&&tag(w)==m.tag,"state or tag changed");
        const auto mon=w->m_monitor.lock();require(mon&&mon->m_enabled&&mon->m_name==a.name&&mon->m_id==a.monitor&&mon->m_activeWorkspace==w->m_workspace&&!mon->m_activeSpecialWorkspace&&a.workspace>0&&w->m_workspace->numberedID().value_or(0)==static_cast<Workspace::WorkspaceIDContainer>(a.workspace)&&fits(mon->logicalBoxMinusReserved(),a.work),"monitor or workspace changed");
        const auto t=w->layoutTarget();require(t&&t->floating()&&t->type()==Layout::TARGET_TYPE_WINDOW&&!w->m_ruleApplicator->keepAspectRatio().valueOrDefault(),"unsupported target");return t;
    }throw std::runtime_error("identity missing");
}
static void place(const SP<Layout::ITarget>& t,const CBox& b){if(fits(t->position(),b)&&std::abs(t->position().x-b.x)<.1&&std::abs(t->position().y-b.y)<.1&&std::abs(t->position().w-b.w)<.1&&std::abs(t->position().h-b.h)<.1)return;t->damageEntire();t->setPositionGlobal(b);t->warpPositionSize();t->damageEntire();}
static Split::Tile tile(const Member& m){return {m.box.x,m.box.y-m.bar,m.box.w,m.box.h+m.bar,m.bar};}
static std::array<Split::Tile,3> tiles(const Active& a){return {tile(a.members[0]),tile(a.members[1]),tile(a.members[2])};}
static std::array<CBox,4> mainExpected(const Active& a,int split){
 auto t=Split::mainBoxes(tiles(a),a.axis,split,a.gap,a.right);std::array<CBox,4> b{};
 for(int i=0;i<3;++i){b[i]=CBox{t[i].x,t[i].y+t[i].bar,t[i].w,t[i].h-t[i].bar};}
 return b;
}
static std::array<Split::Tile,4> gridTiles(const Active& a){return {tile(a.members[0]),tile(a.members[1]),tile(a.members[2]),tile(a.members[3])};}
static std::array<CBox,4> gridExpected(const Active& a,int split){
 auto t=Split::gridBoxes(gridTiles(a),a.axis,split,a.gap,a.right);std::array<CBox,4> b{};
 for(int i=0;i<4;++i)b[i]=CBox{t[i].x,t[i].y+t[i].bar,t[i].w,t[i].h-t[i].bar};
 return b;
}
static bool affected(const Active& a,int i){return a.locked?i==a.driver:a.grid?true:a.main?(a.axis==Split::MainAxis::X||i!=0):(i==a.pair||i==a.pair+1);}
static std::array<CBox,4> expected(const Active& a){
    std::array<CBox,4> boxes{};for(int i=0;i<a.count;++i)boxes[i]=a.members[i].box;
    if(a.grid&&!a.locked)return gridExpected(a,a.split);
    if(a.main&&!a.locked)return mainExpected(a,a.split);
    if(!a.locked){auto& l=boxes[a.pair];auto& r=boxes[a.pair+1];l.w=a.split-a.left;r.x=a.split+a.gap;r.w=a.right-r.x;}
    return boxes;
}
static std::array<SP<Layout::ITarget>,4> targets(const Active& a){
    std::array<SP<Layout::ITarget>,4> ts{};for(int i=0;i<a.count;++i){ts[i]=target(a,a.members[i]);for(int j=0;j<i;++j)require(ts[i]!=ts[j],"duplicate target");}return ts;
}
static std::unique_ptr<Active> start(const SP<Layout::ITarget>& dragged,const Vector2D& cursor){
    auto a=std::make_unique<Active>(); const auto slash=registry.find_last_of('/');
    a->lock.fd=open((registry.substr(0,slash)+"/groups.lock").c_str(),O_RDWR|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);if(!regular(a->lock.fd)||flock(a->lock.fd,LOCK_EX|LOCK_NB))return {};
    a->data=readRegistry();auto& groups=a->data.at("groups");const auto w=dragged->window();const auto addr=address(w),sid=stable(w);
    for(size_t i=0;i<groups.size();++i){auto& g=groups[i];int count=g.at("layout")=="grid-2x2"?4:g.at("layout")=="two-columns"?2:(g.at("layout")=="three-columns"||g.at("layout")=="main-plus-two")?3:0;
        if(!count||g.at("members").size()!=static_cast<size_t>(count))continue;
        auto& ms=g.at("members");int driver=-1;for(int j=0;j<count;++j)if(ms[j].at("address")==addr&&ms[j].at("stable_id")==sid)driver=ms[j].at("slot").get<int>()-1;
        if(driver<0||driver>=count)continue;
        a->main=g.at("layout")=="main-plus-two";a->grid=g.at("layout")=="grid-2x2";a->count=count;a->group=i;a->driver=driver;std::array<bool,4> seen{};
        for(int j=0;j<count;++j){int slot=ms[j].at("slot").get<int>()-1;require(slot>=0&&slot<count&&!seen[slot],"slots invalid");seen[slot]=true;a->members[slot]=parseMember(ms[j],j);}
        const auto& gm=g.at("monitor");a->name=gm.at("name").get<std::string>();a->monitor=gm.at("id").get<int>();a->workspace=gm.at("workspace").get<int>();a->work=box(gm.at("usable"));
        std::array<Split::Column,3> columns{};for(int j=0;j<count&&!a->grid;++j){const auto& b=a->members[j].box;columns[j]={b.x,b.y,b.w,b.h,a->members[j].bar};}
        const auto now=dragged->position();
        if(a->grid){
            auto t=gridTiles(*a);require(Split::fullGrid(t,a->work.x,a->work.y,a->work.w,a->work.h),"not a full grid layout");
            const int bar=a->members[driver].bar;const auto grab=Split::gridGrab(t[driver],{now.x,now.y-bar,now.w,now.h+bar,bar},driver,cursor.x,cursor.y);
            if(grab.axis==Split::MainAxis::None)return {};
            a->axis=grab.axis;a->locked=grab.axis==Split::MainAxis::Locked;
            if(grab.axis==Split::MainAxis::Y){a->left=std::lround(t[0].y);a->right=std::lround(t[2].y+t[2].h);a->split=std::lround(t[0].y+t[0].h);a->gap=std::lround(t[2].y-t[0].y-t[0].h);}
            else {a->left=std::lround(t[0].x);a->right=std::lround(t[1].x+t[1].w);a->split=std::lround(t[0].x+t[0].w);a->gap=std::lround(t[1].x-t[0].x-t[0].w);}
            auto ts=targets(*a);require(ts[driver]==dragged,"driver changed");for(int j=0;j<count;++j)if(j!=driver)require(fits(ts[j]->position(),a->members[j].box),"neighbor changed");
            a->anchor=grab.initial-a->split;dprintf(fd,"%s layout=grid-2x2 driver=%d axis=%d split=%d\n",a->locked?"OUTER-LOCK-BEGIN":"SYNC-BEGIN",driver+1,static_cast<int>(a->axis),a->split);return a;
        }
        if(a->main){
            auto t=tiles(*a);require(Split::fullMain(t,a->work.x,a->work.y,a->work.w,a->work.h),"not a full main layout");
            const int bar=a->members[driver].bar;const auto grab=Split::mainGrab(t[driver],{now.x,now.y-bar,now.w,now.h+bar,bar},driver,cursor.x,cursor.y);
            if(grab.axis==Split::MainAxis::None)return {};
            a->axis=grab.axis;a->locked=grab.axis==Split::MainAxis::Locked;
            if(grab.axis==Split::MainAxis::Y){a->left=std::lround(t[1].y);a->right=std::lround(t[2].y+t[2].h);a->split=std::lround(t[1].y+t[1].h);a->gap=std::lround(t[2].y-t[1].y-t[1].h);}
            else {a->left=std::lround(t[0].x);a->right=std::lround(t[1].x+t[1].w);a->split=std::lround(t[0].x+t[0].w);a->gap=std::lround(t[1].x-t[0].x-t[0].w);}
            auto ts=targets(*a);require(ts[driver]==dragged,"driver changed");for(int j=0;j<count;++j)if(j!=driver)require(fits(ts[j]->position(),a->members[j].box),"neighbor changed");
            a->anchor=grab.initial-a->split;dprintf(fd,"%s layout=main-plus-two driver=%d axis=%d split=%d\n",a->locked?"OUTER-LOCK-BEGIN":"SYNC-BEGIN",driver+1,static_cast<int>(a->axis),a->split);return a;
        }
        require(Split::fullColumns(columns,count,a->work.x,a->work.y,a->work.w,a->work.h),"not a full column layout");
        const auto grab=Split::chooseEdge(columns[driver],{now.x,now.y,now.w,now.h,a->members[driver].bar},driver,count,cursor.x,cursor.y);
        if(grab.kind==Split::GrabKind::None)return {};
        a->locked=grab.kind==Split::GrabKind::Locked;a->pair=a->locked?std::min(driver,count-2):grab.pair;
        auto& l=a->members[a->pair].box;auto& r=a->members[a->pair+1].box;
        a->left=std::lround(l.x);a->right=std::lround(r.x+r.w);a->split=std::lround(l.x+l.w);a->gap=std::lround(r.x-l.x-l.w);
        auto ts=targets(*a);require(ts[driver]==dragged,"driver changed");for(int j=0;j<count;++j)if(j!=driver)require(fits(ts[j]->position(),a->members[j].box),"neighbor changed");
        a->anchor=grab.initialX-a->split;dprintf(fd,"%s driver=%d split=%d group=%zu columns=%d pair=%d\n",a->locked?"OUTER-LOCK-BEGIN":"SYNC-BEGIN",driver+1,a->split,i,count,a->pair+1);return a;
    }return {};
}
static void motion(){
    if(!g_layoutManager||!g_pInputManager)return;
    const auto& dc=g_layoutManager->dragController();
    if(dc->mode()!=MBIND_RESIZE||!dc->target()||!dc->target()->window()||!dc->target()->floating()||!compatibleWindow(dc->target()->window())||!Life::supportedTitle(dc->target()->window()->metadata().title()))return;
    auto dragged=dc->target();const auto cursor=g_pInputManager->getMouseCoordsInternal();
    if(!checked){checked=true;active=start(dragged,cursor);}
    if(!active)return;
    auto& a=*active;auto ts=targets(a);require(ts[a.driver]==dragged,"driver changed");
    if(a.locked){for(int j=0;j<a.count;++j)if(j!=a.driver)require(fits(ts[j]->position(),a.members[j].box),"neighbor changed during outer lock");a.touched=true;place(dragged,a.members[a.driver].box);return;}
    // Only the two adjacent slots move. Reject changes to any inactive slot.
    const auto prev=expected(a);for(int j=0;j<a.count;++j)if(j!=a.driver)require(fits(ts[j]->position(),prev[j]),"neighbor changed during resize");
    if(a.grid){
        const bool rows=a.axis==Split::MainAxis::Y;std::array<int,4> mins{},maxs{};
        for(int i=0;i<4;++i){const auto mn=ts[i]->minSize().value_or(Vector2D{200,200}),mx=ts[i]->maxSize().value_or(Vector2D{32768,32768});
            const auto& b=a.members[i].box;const int bar=rows?a.members[i].bar:0;
            const double cross=rows?b.w:b.h;require(cross>=std::max(200.,static_cast<double>(rows?mn.x:mn.y))&&cross<=(rows?mx.x:mx.y),"cross-axis limits changed");
            mins[i]=std::max(200,static_cast<int>(std::ceil(std::clamp<double>(rows?mn.y:mn.x,0.,32768.))))+bar;
            maxs[i]=static_cast<int>(std::floor(std::clamp<double>(rows?mx.y:mx.x,0.,32768.)))+bar;
        }
        const auto bounds=Split::gridLimits(a.axis,a.left,a.right,a.gap,mins,maxs);require(bounds.has_value(),"no compatible grid axis limits");
        const int next=Split::clamp((rows?cursor.y:cursor.x)-a.anchor,*bounds),old=a.split;const auto boxes=gridExpected(a,next);
        a.touched=true;const bool firstShrinks=next<old;
        for(bool first:{firstShrinks,!firstShrinks})for(int i=0;i<4;++i)if(Split::gridFirst(a.axis,i)==first)place(ts[i],boxes[i]);
        a.split=next;showHud(a,ts);return;
    }
    if(a.main){
        const bool rows=a.axis==Split::MainAxis::Y;std::array<int,3> mins{},maxs{};
        for(int i=0;i<3;++i){if(rows&&i==0)continue;const auto mn=ts[i]->minSize().value_or(Vector2D{200,200}),mx=ts[i]->maxSize().value_or(Vector2D{32768,32768});
            const auto& b=a.members[i].box;const int bar=rows?a.members[i].bar:0;
            const double cross=rows?b.w:b.h;require(cross>=std::max(200.,static_cast<double>(rows?mn.x:mn.y))&&cross<=(rows?mx.x:mx.y),"cross-axis limits changed");
            mins[i]=std::max(200,static_cast<int>(std::ceil(std::clamp<double>(rows?mn.y:mn.x,0.,32768.))))+bar;
            maxs[i]=static_cast<int>(std::floor(std::clamp<double>(rows?mx.y:mx.x,0.,32768.)))+bar;
        }
        const auto bounds=rows?Split::proportionalLimits(a.left,a.right,a.gap,mins[1],maxs[1],mins[2],maxs[2]):Split::mainWidthLimits(a.left,a.right,a.gap,mins,maxs);require(bounds.has_value(),"no compatible axis limits");
        const int next=Split::clamp((rows?cursor.y:cursor.x)-a.anchor,*bounds),old=a.split;const auto boxes=mainExpected(a,next);
        a.touched=true;
        // Shrink the losing side first; never touch the main window during a row adjustment.
        if(rows){if(next>=old){place(ts[2],boxes[2]);place(ts[1],boxes[1]);}else{place(ts[1],boxes[1]);place(ts[2],boxes[2]);}}
        else{if(next>=old){place(ts[1],boxes[1]);place(ts[2],boxes[2]);place(ts[0],boxes[0]);}else{place(ts[0],boxes[0]);place(ts[1],boxes[1]);place(ts[2],boxes[2]);}}
        a.split=next;showHud(a,ts);return;
    }
    auto& t0=ts[a.pair];auto& t1=ts[a.pair+1];
    auto minW=[](const auto& t){return std::max(200,static_cast<int>(std::ceil(std::clamp<double>(t->minSize().value_or(Vector2D{200,200}).x,0.0,32768.0))));};
    auto maxW=[](const auto& t){return static_cast<int>(std::floor(std::clamp<double>(t->maxSize().value_or(Vector2D{32768,32768}).x,0.0,32768.0)));};
    auto heightOK=[](const auto& t,double h){const auto mn=t->minSize().value_or(Vector2D{200,200}),mx=t->maxSize().value_or(Vector2D{32768,32768});return h>=std::max(200.0,static_cast<double>(mn.y))&&h<=mx.y;};
    require(heightOK(t0,a.members[a.pair].box.h)&&heightOK(t1,a.members[a.pair+1].box.h),"height limits changed");
    int total=0;for(int j=0;j<a.count;++j)total+=std::lround(a.members[j].box.w);
    const auto bounds=a.count==2?Split::proportionalLimits(a.left,a.right,a.gap,minW(t0),maxW(t0),minW(t1),maxW(t1)):Split::groupLimits(a.left,a.right,a.gap,total,minW(t0),maxW(t0),minW(t1),maxW(t1));require(bounds.has_value(),"no compatible width");
    int next=Split::clamp(cursor.x-a.anchor,*bounds),old=a.split;auto boxes=expected(a);boxes[a.pair].w=next-a.left;boxes[a.pair+1].x=next+a.gap;boxes[a.pair+1].w=a.right-boxes[a.pair+1].x;
    a.touched=true;if(next>=old){place(t1,boxes[a.pair+1]);place(t0,boxes[a.pair]);}else{place(t0,boxes[a.pair]);place(t1,boxes[a.pair+1]);}
    a.split=next;showHud(a,ts);
}
static void finish(){
    clearHud();if(!active)return;auto a=std::move(active);if(!a->touched)return;
    auto ts=targets(*a);const auto want=expected(*a);std::string code;std::array<std::string,4> next;std::array<CBox,4> actual{};
    for(int i=0;i<a->count;++i){const auto& m=a->members[i];actual[i]=ts[i]->position();require(fits(actual[i],want[i]),"final geometry mismatch");const auto& b=actual[i];next[i]="desktop-v53-snap_"+std::to_string(m.ow)+"_"+std::to_string(m.oh)+"_"+std::to_string(std::lround(b.w))+"_"+std::to_string(std::lround(b.h));
        if(a->count>=3&&!affected(*a,i))next[i]=m.tag;}
    for(int i=0;i<a->count;++i){const auto& m=a->members[i];if(next[i]==m.tag)continue;code+="do local id='address:"+m.address+"'; local w=hl.get_window(id); assert(w and w.floating and not w.pinned and w.fullscreen==0 and w.fullscreen_client==0); hl.dispatch(hl.dsp.window.tag({window=id,tag='+"+next[i]+"'})); hl.dispatch(hl.dsp.window.tag({window=id,tag='-"+m.tag+"'})); end; ";}
    if(!code.empty())require(HyprlandAPI::invokeHyprctlCommand("eval",code)=="ok","tag dispatch failed");
    for(int i=0;i<a->count;++i){auto& m=a->members[i];require(tag(ts[i]->window())==next[i],"tag verification failed");if(a->count>=3&&!affected(*a,i))continue;auto& j=a->data["groups"][a->group]["members"][m.index];j["tag"]=next[i];j["client"]=jsonBox(actual[i]);auto b=actual[i];b.y-=m.bar;b.h+=m.bar;j["outer"]=jsonBox(b);}
    saveRegistry(a->data);dprintf(fd,"%s split=%d columns=%d pair=%d widths=%.0f,%.0f,%.0f,%.0f registry=ok\n",a->locked?"OUTER-LOCK-END":"SYNC-END",a->split,a->count,a->pair+1,actual[0].w,actual[1].w,a->count>=3?actual[2].w:0.,a->count==4?actual[3].w:0.);
}
static void fail(const char* message){if(fd>=0)dprintf(fd,"SYNC-SKIPPED %s\n",message);}
// Group membership is ephemeral. Never modify an individual window or its Edge Snap tags.
static SP<CEventLoopTimer> lifeTimer;
static std::array<CHyprSignalListener,13> lifeListeners;
static int lifeRetries=0;
static bool lifeMoveSeen=false;
static Life::MemberState lifeState(const Json& v,const Json& gm){
    const auto addr=v.at("address").get<std::string>(),sid=v.at("stable_id").get<std::string>();
    const auto cls=v.at("class").get<std::string>(),memory=v.at("tag").get<std::string>();
    const auto saved=box(v.at("client"));
    const auto name=gm.at("name").get<std::string>();const int mid=gm.at("id").get<int>(),ws=gm.at("workspace").get<int>();
    require(ws>0,"lifecycle invalid workspace");
    Life::MemberState s; s.found=false;
    for(const auto& w:Desktop::windowState()->windows()){
        if(!w||address(w)!=addr)continue;
        s.found=true;s.identity=stable(w)==sid&&w->metadata().appID()==cls;if(!s.identity)return s;
        s.eligible=compatibleWindow(w)&&w->mapped()&&!w->isHidden()&&!(w->m_state & Desktop::View::WINDOW_STATE_PINNED);
        if(!s.eligible)return s;
        const auto t=w->layoutTarget();
        const auto modes=Fullscreen::controller()->getFullscreenModes(w);
        s.eligible=(!w->m_workspace||!w->onSpecialWorkspace())&&static_cast<int>(modes.internal)==0&&static_cast<int>(modes.client)==0;
        if(!s.eligible)return s;
        // A temporarily unavailable target is unknown, not evidence of detachment.
        if(t&&!t->floating()){s.eligible=false;return s;}
        if(t&&t->type()!=Layout::TARGET_TYPE_WINDOW){s.eligible=false;return s;}
        const auto mon=w->m_monitor.lock();
        s.locationKnown=!!mon&&!!w->m_workspace;
        if(s.locationKnown)s.location=mon->m_id==mid&&mon->m_name==name&&w->m_workspace->numberedID().value_or(0)==static_cast<Workspace::WorkspaceIDContainer>(ws);
        // A different active workspace is NOT an invalidation criterion.
        s.memoryKnown=!!w->m_ruleApplicator;
        if(s.memoryKnown){int snaps=0;bool match=false,max=false;for(const auto& t:w->m_ruleApplicator->m_tagKeeper.getTags()){
            if(t.starts_with("desktop-v5-max_"))max=true;
            if(t.starts_with("desktop-v53-snap_")){++snaps;match=t==memory;}
        }s.memory=!max&&snaps==1&&match;}
        s.geometryKnown=!!t;if(t)s.geometry=fits(t->position(),saved);
        return s;
    }return s;
}
static void lifeSchedule() noexcept {
    try{if(lifeTimer&&!lifeTimer->armed()){lifeRetries=0;lifeTimer->updateTimeout(std::chrono::milliseconds(80));}}catch(...){}
}
static void lifeRetry() noexcept {
    try{if(lifeTimer&&++lifeRetries<=25)lifeTimer->updateTimeout(std::chrono::milliseconds(100));}catch(...){}
}
static void lifeReconcile() noexcept {
    try{
        if(busy||active){lifeRetry();return;}
        if(!g_layoutManager||!Desktop::windowState()||!Fullscreen::controller())return;
        const auto& dc=g_layoutManager->dragController();
        // Never inspect the uncommitted geometry of a native or synchronized resize.
        // The ended signal schedules another check after finish() writes the registry.
        if(dc&&dc->target()&&dc->mode()==MBIND_RESIZE)return;
        if(access(registry.c_str(),F_OK)!=0){if(errno!=ENOENT)fail("lifecycle registry inaccessible");return;}
        const auto slash=registry.find_last_of('/');File lock;
        lock.fd=open((registry.substr(0,slash)+"/groups.lock").c_str(),O_RDWR|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
        if(!regular(lock.fd)){fail("lifecycle lock unavailable");return;}
        if(flock(lock.fd,LOCK_EX|LOCK_NB)){if(errno==EWOULDBLOCK||errno==EAGAIN)lifeRetry();else fail("lifecycle lock failed");return;}
        auto data=readRegistry();auto kept=Json::array();std::vector<std::pair<std::string,Life::Reason>> removed;
        // Complete the entire validation pass before writing anything.
        for(const auto& g:data.at("groups")){
            const auto id=g.at("id").get<std::string>();const auto layout=g.at("layout").get<std::string>();
            require(std::regex_match(id,std::regex("[0-9a-f]{32}")),"lifecycle invalid group ID");
            const int expectedCount=Life::count(layout);const auto& ms=g.at("members");
            require(expectedCount&&ms.is_array()&&ms.size()<=4,"lifecycle invalid group format");
            std::array<Life::MemberState,4> states{};std::array<bool,4> seen{};
            for(size_t i=0;i<ms.size();++i){const auto& v=ms.at(i);const int slot=v.at("slot").get<int>()-1;
                require(slot>=0&&slot<expectedCount&&!seen[slot],"lifecycle invalid slot");seen[slot]=true;states[i]=lifeState(v,g.at("monitor"));}
            auto reason=Life::group(expectedCount,static_cast<int>(ms.size()),states);
            if(reason==Life::Reason::Keep)kept.push_back(g);else removed.emplace_back(id,reason);
        }
        // While moving a still-registered window, allow a later motion to schedule
        // another check. Unregistered windows never cause repeated drag-time scans.
        if(dc&&dc->target()&&dc->mode()==MBIND_MOVE&&dc->target()->window()){
            const auto w=dc->target()->window();const auto addr=address(w),sid=stable(w);
            for(const auto& g:kept)for(const auto& v:g.at("members"))if(v.at("address")==addr&&v.at("stable_id")==sid)lifeMoveSeen=false;
        }
        if(!removed.empty()){data["groups"]=std::move(kept);saveRegistry(data);for(const auto& [id,reason]:removed)dprintf(fd,"GROUP-DETACHED id=%s reason=%s\n",id.c_str(),Life::label(reason));}
    }catch(const std::exception& e){if(fd>=0)dprintf(fd,"LIFECYCLE-SKIPPED %s\n",e.what());}catch(...){fail("lifecycle unknown error");}
}
static void lifeInit(){
    require(!!g_pEventLoopManager,"event loop unavailable");
    lifeTimer=makeShared<CEventLoopTimer>(std::nullopt,[](SP<CEventLoopTimer>,void*){lifeReconcile();},nullptr);
    g_pEventLoopManager->addTimer(lifeTimer);
    auto& ev=Event::bus()->m_events;
    lifeListeners[0]=ev.window.close.listen([](PHLWINDOW){lifeSchedule();});
    lifeListeners[1]=ev.window.destroy.listen([](PHLWINDOWREF){lifeSchedule();});
    lifeListeners[2]=ev.window.fullscreen.listen([](PHLWINDOW){lifeSchedule();});
    lifeListeners[3]=ev.window.minimize.listen([](PHLWINDOW,bool){lifeSchedule();});
    lifeListeners[4]=ev.window.floating.listen([](PHLWINDOW){lifeSchedule();});
    lifeListeners[5]=ev.window.pin.listen([](PHLWINDOW){lifeSchedule();});
    lifeListeners[6]=ev.window.moveToWorkspace.listen([](PHLWINDOW,PHLWORKSPACE){lifeSchedule();});
    lifeListeners[7]=ev.window.updateRules.listen([](PHLWINDOW){lifeSchedule();});
    lifeListeners[8]=ev.workspace.moveToMonitor.listen([](PHLWORKSPACE,PHLMONITOR){lifeSchedule();});
    lifeListeners[9]=ev.monitor.layoutChanged.listen([]{lifeSchedule();});
    lifeListeners[10]=g_layoutManager->dragController()->m_events.ended.listen([]{lifeMoveSeen=false;lifeSchedule();});
    lifeListeners[11]=g_layoutManager->dragController()->m_events.motion.listen([]{
        const auto& dc=g_layoutManager->dragController();if(dc&&dc->target()&&dc->mode()==MBIND_MOVE&&!lifeMoveSeen){lifeMoveSeen=true;lifeSchedule();}
    });
    lifeListeners[12]=ev.window.open.listen([](PHLWINDOW){lifeSchedule();});
    lifeSchedule();
}
static void lifeCleanup(){
    for(auto& listener:lifeListeners)listener.reset();
    if(lifeTimer){lifeTimer->cancel();if(g_pEventLoopManager)g_pEventLoopManager->removeTimer(lifeTimer);lifeTimer.reset();}
    lifeMoveSeen=false;lifeRetries=0;
}

static void cleanup(){lifeCleanup();hudListener.reset();clearHud();for(auto& tex:hudTextures)tex.reset();motionListener.reset();endedListener.reset();active.reset();checked=false;if(fd>=0){close(fd);fd=-1;}}
APICALL EXPORT std::string PLUGIN_API_VERSION(){return HYPRLAND_API_VERSION;}
APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle){
    require(std::string(__hyprland_api_get_hash())==__hyprland_api_get_client_hash(),"ABI mismatch");
    try{const char* rt=getenv("XDG_RUNTIME_DIR"),*sig=getenv("HYPRLAND_INSTANCE_SIGNATURE");require(rt&&*rt&&sig&&std::regex_match(sig,std::regex("[A-Za-z0-9_-]{1,200}"))&&g_layoutManager&&g_pInputManager,"session unavailable");registry=std::string(rt)+"/snap-layout-manager/"+sig+"/groups.json";
        fd=open((std::string(rt)+"/snap-layout-resize-v055152.log").c_str(),O_WRONLY|O_CREAT|O_APPEND|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);require(regular(fd),"unsafe log");
        hudListener=Event::bus()->m_events.render.stage.listen([](const Event::SRenderStageEvent& event){renderHud(event);});
        motionListener=g_layoutManager->dragController()->m_events.motion.listen([]{if(busy)return;busy=true;try{motion();}catch(const std::exception& e){fail(e.what());try{finish();}catch(...){fail("commit failed; reapply layout");}active.reset();}catch(...){clearHud();active.reset();fail("unknown error");}busy=false;});
        endedListener=g_layoutManager->dragController()->m_events.ended.listen([]{if(busy)return;busy=true;try{finish();}catch(const std::exception& e){fail(e.what());}catch(...){fail("unknown end error");}active.reset();checked=false;busy=false;});
        require(HyprlandAPI::addLuaFunction(handle,"snaplayout","target_info",describeTarget),"target_info unavailable");
        lifeInit();
        dprintf(fd,"=== multi-axis resize + lifecycle experimental 0.5.5.1.6.4 ===\n");return {"snap-layout-resize-sync","Experimental managed window layouts, HUD and lifecycle","local","0.5.5.1.6.4"};
    }catch(...){cleanup();throw;}}
APICALL EXPORT void PLUGIN_EXIT(){cleanup();}
