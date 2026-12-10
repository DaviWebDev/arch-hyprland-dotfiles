
// Native drag observer + edge drop, Hyprland 0.57.2.
#include "edge-command.hpp"
#include "preview-zone.hpp"
#include "preview-animation.hpp"
#include "preview-palette.hpp"
#include "preview-palette-path.hpp"
#include <chrono>
#include <cerrno>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/state/MonitorState.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/render/pass/RectPassElement.hpp>
#include <cmath>
#include <algorithm>
#include <cctype>
#include <hyprland/src/managers/fullscreen/FullscreenController.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/layout/LayoutManager.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/layout/target/Target.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowMetadata.hpp>
#include <hyprland/src/desktop/rule/windowRule/WindowRuleApplicator.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <wayland-server-core.h>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <string>
#include <stdexcept>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

static int fd = -1;
static wl_event_source* timer = nullptr;
static CHyprSignalListener endedListener;
static CHyprSignalListener previewListener;
struct Preview { PHLMONITORREF monitor; DesktopAnimation::Transition transition; DesktopAnimation::Frame frame; };
static std::optional<Preview> preview;
static std::optional<uint32_t> themePrimary;
static std::chrono::steady_clock::time_point nextPaletteRead{};
static bool paletteStatusKnown=false, paletteValid=false;
// Read a bounded regular file, outside the render callback. Atomic palette
// replacement is supported by reopening its path, never watching an old inode.
static std::optional<uint32_t> readThemePrimary() {
    const int pf=open(PREVIEW_PALETTE_PATH,O_RDONLY|O_NONBLOCK|O_CLOEXEC);
    if(pf<0) return {};
    struct Guard { int fd; ~Guard(){ close(fd); } } guard{pf};
    struct stat st{};
    constexpr size_t limit=65536;
    if(fstat(pf,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 || st.st_size>static_cast<off_t>(limit)) return {};
    std::string content; content.reserve(static_cast<size_t>(st.st_size));
    char buffer[4096];
    for(;;) {
        const auto n=read(pf,buffer,sizeof(buffer));
        if(n<0 && errno==EINTR) continue;
        if(n<0 || content.size()+static_cast<size_t>(n)>limit) return {};
        if(n==0) break;
        content.append(buffer,static_cast<size_t>(n));
    }
    return DesktopTheme::primary(content);
}
static bool refreshTheme() {
    const auto now=std::chrono::steady_clock::now();
    if(now<nextPaletteRead) return false;
    nextPaletteRead=now+std::chrono::milliseconds(500);
    const auto color=readThemePrimary();
    const bool changed=color && color!=themePrimary;
    if(color) {
        if(changed || !paletteStatusKnown || !paletteValid)
            dprintf(fd,"PREVIEW-THEME primary=#%06x\n",static_cast<unsigned>(*color));
        themePrimary=color;
    } else if(!paletteStatusKnown || paletteValid) {
        dprintf(fd,"PREVIEW-THEME palette unavailable; %s\n",themePrimary?"retaining last valid color":"using default blue");
    }
    paletteStatusKnown=true; paletteValid=color.has_value();
    return changed;
}
static CHyprColor previewColor(float alpha,bool outline) {
    if(!themePrimary) return outline?CHyprColor(0.24F,0.56F,0.98F,alpha):CHyprColor(0.20F,0.47F,0.88F,alpha);
    const auto c=*themePrimary;
    return CHyprColor(static_cast<float>((c>>16)&255)/255.F,static_cast<float>((c>>8)&255)/255.F,static_cast<float>(c&255)/255.F,alpha);
}

// Visual reference: rawritude, Omarchy Windows, MIT. See PREVIEW-LICENSE.txt.
// Hyprland 0.57.2 uses a synchronous stage event with a render context.
static void damagePreview(const CBox& box) {
    if (g_pHyprRenderer) g_pHyprRenderer->damageBox(CBox{box.x-12,box.y-12,box.w+24,box.h+24});
}
static double previewNow() {
    return std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
static CBox previewBox(const DesktopAnimation::Rect& r) { return CBox{r.x,r.y,r.w,r.h}; }
static void discardPreview() {
    if (!preview) return;
    const auto box=previewBox(preview->frame.box);
    preview.reset();
    damagePreview(box);
}
static void clearPreview() {
    if (!preview || preview->transition.toOpacity==0.) return;
    if (preview->frame.opacity<=0.) { discardPreview(); return; }
    preview->transition=DesktopAnimation::leave(preview->frame,previewNow());
}
static void advancePreview() {
    if (!preview) return;
    const auto m=preview->monitor.lock();
    if (!m || !m->m_enabled) { discardPreview(); return; }
    const auto frame=DesktopAnimation::sample(preview->transition,previewNow());
    if(frame.settled && frame.opacity<=0.) { discardPreview(); return; }
    const auto old=preview->frame;
    preview->frame=frame;
    if (!DesktopAnimation::same(old.box,frame.box) || old.opacity!=frame.opacity) {
        damagePreview(previewBox(old.box));
        if (!DesktopAnimation::same(old.box,frame.box)) damagePreview(previewBox(frame.box));
    }
}
static void showPreview(const PHLMONITOR& m,const CBox& b) {
    const bool recolor=refreshTheme();
    const DesktopAnimation::Rect target{b.x,b.y,b.w,b.h};
    if(preview && preview->monitor.lock()==m) {
        if(recolor) damagePreview(previewBox(preview->frame.box));
        if(preview->transition.toOpacity==1. && DesktopAnimation::same(preview->transition.to,target)) return;
        preview->transition=DesktopAnimation::retarget(preview->frame,target,previewNow());
        return;
    }
    discardPreview(); // Never interpolate across monitors.
    const auto transition=DesktopAnimation::enter(target,previewNow());
    preview=Preview{m,transition,{target,0.,false}};
    damagePreview(b);
}
static void renderPreview(const Event::SRenderStageEvent& event) {
    if (!preview || event.stage!=RENDER_POST_WINDOWS || !event.context || !event.monitor || preview->monitor.lock()!=event.monitor) return;
    const auto opacity=static_cast<float>(preview->frame.opacity);
    if(opacity<=0.F) return;
    auto outer=previewBox(preview->frame.box);
    outer.translate(-event.monitor->m_position).scale(event.monitor->m_scale).round();
    const auto border=std::max(1.0,std::round(2.0*event.monitor->m_scale));
    if (outer.w<=2*border || outer.h<=2*border) return;
    auto& ctx=event.context->get();
    CRectPassElement::SRectData outline;
    outline.box=outer; outline.color=previewColor(0.70F*opacity,true);
    // Draw a translucent fill with live blur and a separate crisp outline.
    // Four strips avoid tinting the whole preview twice.
    outline.round=0;
    const CBox strips[]={{outer.x,outer.y,outer.w,border},{outer.x,outer.y+outer.h-border,outer.w,border},
        {outer.x,outer.y+border,border,outer.h-2*border},{outer.x+outer.w-border,outer.y+border,border,outer.h-2*border}};
    for (const auto& b:strips) {
        outline.box=b;
        Render::IHyprRenderer::addPassElement(ctx,makeUnique<CRectPassElement>(outline));
    }
    CRectPassElement::SRectData fill;
    fill.box=CBox{outer.x+border,outer.y+border,outer.w-2*border,outer.h-2*border};
    fill.color=previewColor(0.22F*opacity,false);
    // Use the compositor's native blur pass, never an extra surface.
    // As in Omarchy Windows, fade the blur with the preview opacity.
    fill.blur=true;
    fill.xray=false;
    fill.blurA=0.48F*opacity;
    Render::IHyprRenderer::addPassElement(ctx,makeUnique<CRectPassElement>(fill));
}
static constexpr int SAMPLE_MS = 20;
struct Observation {
    uintptr_t address = 0;
    unsigned long long stable = 0;
    int mode = 0;
    bool moving = false;
    std::string cls;
    Vector2D begin{}, last{}, size{};
    unsigned samples = 0;
    double peak = 0;
    bool floating = false;
    Vector2D cursorBegin{};
    double cursorPeak = 0;
    int originalW = 0, originalH = 0, snappedW = 0, snappedH = 0;
    std::string snapTag, maxTag;
    bool restoreAttempted = false;
    bool restored = false;
};
static Observation obs;
static unsigned count = 0;
struct Pending { uintptr_t address=0; unsigned long long stable=0; Vector2D cursor{}; };
static Pending pending;
static void applyPending() {
    const auto p = pending; pending = {};
    if (!p.address) return;
    char args[160];
    snprintf(args, sizeof(args), " 0x%llx %llx %.6f %.6f", static_cast<unsigned long long>(p.address), p.stable, p.cursor.x, p.cursor.y);
    const auto result = HyprlandAPI::invokeHyprctlCommand("dispatch", "hl.dsp.exec_cmd([==[" + std::string(EDGE_COMMAND) + args + "]==])");
    dprintf(fd, "DROP dispatch=%s%s\n", result.c_str(), args);
}

static void finish(const char* reason) {
    discardPreview();
    if (!obs.address) {
        if (fd >= 0 && std::string_view(reason) == "signal-ended")
            dprintf(fd, "END without sampled target (very short drag or rejected)\n");
        return;
    }
    const auto c = g_pInputManager->getMouseCoordsInternal();
    if (fd >= 0)
        dprintf(fd, "END reason=%s class=%s address=0x%llx stable=%llx kind=%s mode=%d samples=%u delta=%.0f,%.0f cursor=%.0f,%.0f\n",
                reason, obs.cls.c_str(), static_cast<unsigned long long>(obs.address), obs.stable,
                obs.moving ? "MOVE" : "OTHER", obs.mode, obs.samples,
                obs.last.x-obs.begin.x, obs.last.y-obs.begin.y, c.x, c.y);
    const double displacement = obs.restored ? std::max(obs.cursorPeak, std::hypot(static_cast<double>(c.x-obs.cursorBegin.x), static_cast<double>(c.y-obs.cursorBegin.y))) : obs.peak;
    if (std::string_view(reason) == "signal-ended" && obs.moving && obs.floating && displacement >= 24.0) {
        pending = {obs.address, obs.stable, c};
    }
    if (std::string_view(reason) == "signal-ended" && obs.moving && obs.floating && displacement < 24.0)
        dprintf(fd, "DROP skipped: displacement below threshold (%.1f)\n", displacement);
    if ((!obs.snapTag.empty() || !obs.maxTag.empty()) && !obs.restoreAttempted)
        dprintf(fd,"RESTORE-NOT-ATTEMPTED stable=%llx cursor_peak=%.1f window_peak=%.1f\n",obs.stable,obs.cursorPeak,obs.peak);
    obs = {};
}

// A sampled MOVE must already have crossed the native drag threshold.
// Re-anchor by asking the native controller to recompute its drag baseline.
// No input hook, no helper process, no end/begin cycle.
static bool permitted(const PHLWINDOW& w, bool taggedMax=false) {
    if (!w || !w->mapped() || w->isHidden() || !w->m_workspace || w->onSpecialWorkspace() ||
        static_cast<bool>(w->m_state & Desktop::View::WINDOW_STATE_PINNED) || !w->m_ruleApplicator) return false;
    const auto modes = Fullscreen::controller()->getFullscreenModes(w);
    if (static_cast<int>(modes.internal)!=0 ||
        (static_cast<int>(modes.client)!=0 && !(taggedMax && static_cast<int>(modes.client)==1))) return false;
    auto cls=std::string(w->metadata().appID()), title=std::string(w->metadata().title());
    auto lower=[](unsigned char c){return static_cast<char>(std::tolower(c));};
    std::transform(cls.begin(),cls.end(),cls.begin(),lower);
    std::transform(title.begin(),title.end(),title.begin(),lower);
    if (cls.empty() || title.empty() || cls=="gamescope" || cls=="steam_proton" || cls.starts_with("steam_app_") ||
        cls.ends_with(".exe") || cls.find("quickshell")!=std::string::npos || title.find("picture-in-picture")!=std::string::npos ||
        title.find("picture in picture")!=std::string::npos) return false;
    return true;
}

static void restoreDuringMove(const auto& dc, const auto& t, const PHLWINDOW& w, const Vector2D& cursor) {
    if (obs.restoreAttempted || (obs.snapTag.empty() && obs.maxTag.empty()) || !obs.moving || !obs.floating || obs.peak<6.0 || obs.cursorPeak<6.0 ||
        !dc->dragThresholdReached()) return;
    // Omarchy titlebars cancels the press before InputManager records held
    // buttons. The live native MOVE target and movement thresholds are the
    // authority here; ended signal clears obs before any later sample.
    obs.restoreAttempted=true;
    dprintf(fd,"RESTORE-ATTEMPT stable=%llx held=%d native_threshold=%d cursor_peak=%.1f window_peak=%.1f\n",
        obs.stable, static_cast<int>(g_pInputManager->hasHeldButtons()), static_cast<int>(dc->dragThresholdReached()), obs.cursorPeak, obs.peak);
    const bool fromMax=!obs.maxTag.empty();
    if (!permitted(w,fromMax) || !t->floating() || dc->target()!=t || dc->mode()!=MBIND_MOVE) {
        dprintf(fd,"RESTORE-SKIPPED stable=%llx target/state not permitted\n",obs.stable); return;
    }
    unsigned n=0, maxCount=0; bool same=false, sameMax=false;
    for (const auto& tag : w->m_ruleApplicator->m_tagKeeper.getTags()) {
        if (tag.starts_with("desktop-v5-max_")) { ++maxCount; sameMax=sameMax || tag==obs.maxTag; }
        if (tag.starts_with("desktop-v53-snap_")) { ++n; same=same || tag==obs.snapTag; }
    }
    if ((fromMax ? (maxCount!=1 || !sameMax) : maxCount!=0) ||
        (obs.snapTag.empty() ? n!=0 : (n!=1 || !same))) {
        dprintf(fd,"RESTORE-SKIPPED stable=%llx tag changed\n",obs.stable); return;
    }
    const auto old=t->position();
    if (std::abs(old.size().x-obs.snappedW)>3.0 || std::abs(old.size().y-obs.snappedH)>8.0) {
        dprintf(fd,"RESTORE-SKIPPED stable=%llx geometry changed\n",obs.stable); return;
    }
    const Vector2D size{static_cast<double>(obs.originalW),static_cast<double>(obs.originalH)};
    const auto minimum=t->minSize(), maximum=t->maxSize();
    if ((minimum && (size.x<minimum->x || size.y<minimum->y)) ||
        (maximum && ((maximum->x>0 && size.x>maximum->x) || (maximum->y>0 && size.y>maximum->y)))) {
        dprintf(fd,"RESTORE-SKIPPED stable=%llx size constrained\n",obs.stable); return;
    }
    if (!fromMax && size.x==old.size().x && size.y==old.size().y) {
        dprintf(fd,"RESTORE-SKIPPED stable=%llx original equals current\n",obs.stable); return;
    }
    const double fraction=std::clamp(static_cast<double>((cursor.x-old.pos().x)/old.size().x),0.0,1.0);
    // Negative offset is intentional for server-side decorations above content.
    const double yOffset=std::clamp(static_cast<double>(cursor.y-old.pos().y),-128.0,std::max(0.0,static_cast<double>(size.y)-1.0));
    const Vector2D anchor{fraction*size.x,yOffset};
    const auto stable=obs.stable;
    const auto address=obs.address;
    const auto tag=obs.snapTag;
    const auto maxTag=obs.maxTag;
    char id[32]; snprintf(id,sizeof(id),"0x%llx",static_cast<unsigned long long>(address));
    if (fromMax) {
        // Reuse the desktop motor, including its private normal_boxes and
        // records cleanup. This also clears client maximize when necessary.
        // CSD Steam restores before starting its native MOVE; never compete.
        const auto code=std::string("local id='address:")+id+"'; local w=hl.get_window(id); assert(w and w.floating and not w.pinned and w.fullscreen==0 and (w.fullscreen_client==0 or w.fullscreen_client==1), 'target changed'); local n=0; local found=false; for _,tag in ipairs(w.tags or {}) do if tag:sub(1,#'desktop-v5-max_')=='desktop-v5-max_' then n=n+1; found=found or tag=='"+maxTag+"' end end; assert(n==1 and found, 'max tag changed'); assert(type(windows_desktop_v4_max)=='function', 'desktop motor unavailable'); windows_desktop_v4_max(w.address,true)";
        const auto result=HyprlandAPI::invokeHyprctlCommand("eval",code);
        if (result!="ok" || dc->target()!=t || dc->mode()!=MBIND_MOVE || !permitted(w) || obs.stable!=stable || obs.address!=address) {
            dprintf(fd,"RESTORE-MAX-REJECTED stable=%llx eval=%s\n",stable,result.c_str()); return;
        }
        for (const auto& saved:w->m_ruleApplicator->m_tagKeeper.getTags()) {
            if (saved.starts_with("desktop-v5-max_")) { dprintf(fd,"RESTORE-MAX-REJECTED stable=%llx tag remains\n",stable); return; }
        }
    }
    t->setPositionGlobal(CBox{cursor-anchor,size});
    // updateDragWindow() snapshots the new size, position and pointer hotspot.
    // It may reject a target; do not touch it again in that case.
    if (dc->target()!=t || dc->updateDragWindow() || dc->target()!=t || !w->mapped()) {
        dprintf(fd,"RESTORE-REJECTED stable=%llx native re-anchor\n",stable); return;
    }
    t->warpPositionSize();
    if (obs.stable!=stable || obs.address!=address) return;
    obs.restored=true;
    const auto actual=t->position();
    if (std::abs(actual.size().x-size.x)>3.0 || std::abs(actual.size().y-size.y)>8.0) {
        dprintf(fd,"RESTORE-MISMATCH stable=%llx expected=%.0f,%.0f actual=%.0f,%.0f\n",stable,size.x,size.y,actual.size().x,actual.size().y); return;
    }
    // Remove only this validated geometry tag, using the same public Lua
    // dispatcher that created it. No persistent rule or other tag is changed.
    if (tag.empty()) {
        dprintf(fd,"RESTORE-MAX-APPLIED stable=%llx original=%.0f,%.0f actual=%.0f,%.0f\n",stable,size.x,size.y,actual.size().x,actual.size().y); return;
    }
    const auto code=std::string("local id='address:")+id+"'; local w=hl.get_window(id); assert(w and w.floating and not w.pinned and w.fullscreen==0 and w.fullscreen_client==0, 'target changed'); hl.dispatch(hl.dsp.window.tag({window=id,tag='-"+tag+"'}))";
    const auto result=HyprlandAPI::invokeHyprctlCommand("eval",code);
    dprintf(fd,"%s stable=%llx original=%.0f,%.0f actual=%.0f,%.0f tag_remove=%s\n",fromMax ? "RESTORE-MAX-APPLIED" : "RESTORE-APPLIED",stable,size.x,size.y,actual.size().x,actual.size().y,result.c_str());
}

static void updatePreview(const auto& dc,const auto& t,const PHLWINDOW& w,const Vector2D& cursor) {
    const double displacement=obs.restored?obs.cursorPeak:obs.peak;
    if(!obs.moving || !obs.floating || !dc->dragThresholdReached() || displacement<24.0 || !t->floating() || !permitted(w)) {
        clearPreview(); return;
    }
    std::vector<PHLMONITOR> monitors;
    std::vector<DesktopPreview::Rect> boxes;
    for(const auto& m:State::monitorState()->monitors()) {
        if(!m || !m->m_enabled || m->m_mirrorOf.lock()) continue;
        const auto b=m->logicalBox();
        if(b.w<=0 || b.h<=0) continue;
        monitors.push_back(m); boxes.push_back({b.x,b.y,b.w,b.h});
    }
    const auto hit=DesktopPreview::zone(boxes,cursor.x,cursor.y);
    if(!hit) { clearPreview(); return; }
    const auto m=monitors[hit->index];
    if(w->m_monitor.lock()!=m) { clearPreview(); return; }
    const auto work=m->logicalBoxMinusReserved();
    const auto b=DesktopPreview::placement({work.x,work.y,work.w,work.h},hit->zone);
    if(!b) { clearPreview(); return; }
    showPreview(m,CBox{b->x,b->y,b->w,b->h});
}

static int sample(void*) {
    try {
        if (g_layoutManager && g_pInputManager) {
            const auto& dc = g_layoutManager->dragController();
            const auto t = dc->target();
            if (pending.address) { if (t) pending = {}; else applyPending(); }
            const auto w = t ? t->window() : PHLWINDOW{};
            if (w && w->mapped()) {
                const auto addr = reinterpret_cast<uintptr_t>(w.get());
                const auto stable = static_cast<unsigned long long>(w->metadata().stableID());
                const auto mode = static_cast<int>(dc->mode());
                const auto box = t->position();
                if (obs.address != addr || obs.stable != stable || obs.mode != mode) {
                    finish("target-changed");
                    obs.address = addr; obs.stable = stable; obs.mode = mode;
                    obs.moving = dc->mode() == MBIND_MOVE;
                    obs.floating = t->floating();
                    obs.cls = std::string(w->metadata().appID());
                    obs.begin = box.pos(); obs.last = box.pos(); obs.size = box.size();
                    obs.cursorBegin = g_pInputManager->getMouseCoordsInternal();
                    if (obs.moving && obs.floating && w->m_ruleApplicator) {
                        unsigned snapCount=0, maxCount=0;
                        std::string savedSnap, savedMax;
                        int ow=0, oh=0, sw=0, sh=0, mw=0, mh=0;
                        auto validSize=[](int w,int h){return w>0 && h>0 && w<=65535 && h<=65535;};
                        for (const auto& tag : w->m_ruleApplicator->m_tagKeeper.getTags()) {
                            const std::string saved(tag);
                            if (tag.starts_with("desktop-v5-max_")) {
                                ++maxCount;
                                int x=0,y=0,ww=0,hh=0,used=0;
                                if (sscanf(saved.c_str(),"desktop-v5-max_%d_%d_%d_%d%n",&x,&y,&ww,&hh,&used)==4 && used==static_cast<int>(saved.size()) && validSize(ww,hh)) {
                                    savedMax=saved; mw=ww; mh=hh;
                                }
                            } else if (tag.starts_with("desktop-v53-snap_")) {
                                ++snapCount;
                                int a=0,b=0,c=0,d=0,used=0;
                                if (sscanf(saved.c_str(),"desktop-v53-snap_%d_%d_%d_%d%n",&a,&b,&c,&d,&used)==4 && used==static_cast<int>(saved.size()) && validSize(a,b) && validSize(c,d)) {
                                    savedSnap=saved; ow=a; oh=b; sw=c; sh=d;
                                }
                            }
                        }
                        if (maxCount==1 && !savedMax.empty() && obs.size.x>0 && obs.size.y>0 && obs.cls!="steam" && snapCount<=1 && (snapCount==0 || !savedSnap.empty()) && permitted(w,true)) {
                            // If Preencher was reached from a lateral snap,
                            // use the original floating size, not half-screen.
                            const bool useSnap=!savedSnap.empty() && std::abs(mw-sw)<=3 && std::abs(mh-sh)<=8;
                            obs.originalW=useSnap?ow:mw; obs.originalH=useSnap?oh:mh;
                            obs.snappedW=static_cast<int>(std::round(obs.size.x)); obs.snappedH=static_cast<int>(std::round(obs.size.y));
                            obs.maxTag=savedMax; obs.snapTag=savedSnap;
                            dprintf(fd,"RESTORE-MAX-CANDIDATE stable=%llx tag=%s original=%d,%d source=%s\n",stable,savedMax.c_str(),obs.originalW,obs.originalH,useSnap?"snap":"max");
                        } else if (maxCount==0 && snapCount==1 && !savedSnap.empty()) {
                            const bool matches=std::abs(obs.size.x-sw)<=3.0 && std::abs(obs.size.y-sh)<=8.0;
                            dprintf(fd,"%s stable=%llx tag=%s current=%.0f,%.0f\n",matches?"RESTORE-CANDIDATE":"RESTORE-OBSERVED-MISMATCH",stable,savedSnap.c_str(),obs.size.x,obs.size.y);
                            if (matches) { obs.originalW=ow; obs.originalH=oh; obs.snappedW=sw; obs.snappedH=sh; obs.snapTag=savedSnap; }
                        } else if (maxCount) {
                            dprintf(fd,"RESTORE-MAX-SKIPPED stable=%llx class=%s max_count=%u snap_count=%u (CSD owner or unsupported state)\n",stable,obs.cls.c_str(),maxCount,snapCount);
                        }
                    }
                    dprintf(fd, "BEGIN class=%s address=0x%llx stable=%llx kind=%s mode=%d floating=%d at=%.0f,%.0f size=%.0f,%.0f\n",
                            obs.cls.c_str(), static_cast<unsigned long long>(addr), stable,
                            obs.moving ? "MOVE" : "OTHER", mode, static_cast<int>(t->floating()),
                            obs.begin.x, obs.begin.y, obs.size.x, obs.size.y);
                }
                obs.last = box.pos(); ++obs.samples;
                obs.peak = std::max(obs.peak, std::hypot(static_cast<double>(obs.last.x-obs.begin.x), static_cast<double>(obs.last.y-obs.begin.y)));
                const auto cursor=g_pInputManager->getMouseCoordsInternal();
                obs.cursorPeak=std::max(obs.cursorPeak,std::hypot(static_cast<double>(cursor.x-obs.cursorBegin.x),static_cast<double>(cursor.y-obs.cursorBegin.y)));
                restoreDuringMove(dc,t,w,cursor);
                updatePreview(dc,t,w,cursor);
            } else { if (obs.address) finish("target-cleared"); else clearPreview(); }
            if (++count == 250) dprintf(fd, "heartbeat: 250 samples (~5s)\n");
        }
        advancePreview();
    } catch (...) {
        if (fd >= 0) dprintf(fd, "ERROR: sample exception\n");
        discardPreview(); obs = {};
    }
    if (timer) wl_event_source_timer_update(timer, SAMPLE_MS);
    return 0;
}

static void cleanup() {
    previewListener.reset();
    discardPreview();
    themePrimary.reset(); nextPaletteRead={}; paletteStatusKnown=false; paletteValid=false;
    endedListener.reset();
    if (timer) { wl_event_source_remove(timer); timer = nullptr; }
    obs = {}; pending = {};
    if (fd >= 0) { close(fd); fd = -1; }
}

APICALL EXPORT std::string PLUGIN_API_VERSION() { return HYPRLAND_API_VERSION; }
APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE) {
    if (std::string(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("edge-snap: ABI mismatch");
    try {
        const char* runtime = getenv("XDG_RUNTIME_DIR");
        if (!runtime || !*runtime || !g_layoutManager || !g_pInputManager)
            throw std::runtime_error("edge-snap: missing runtime/controller");
        const auto path = std::string(runtime) + "/desktop-edge-snap-v0543.log";
        fd = open(path.c_str(), O_WRONLY|O_CREAT|O_APPEND|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK, 0600);
        struct stat st{};
        if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid())
            throw std::runtime_error("edge-snap: unsafe log");
        // The native signal is emitted at the end of dragEnd, after cleanup.
        endedListener = g_layoutManager->dragController()->m_events.ended.listen([] {
            try { finish("signal-ended"); } catch (...) { discardPreview(); obs = {}; }
        });
        previewListener=Event::bus()->m_events.render.stage.listen([](const Event::SRenderStageEvent& event) { renderPreview(event); });
        count = 0;
        timer = wl_event_loop_add_timer(g_pCompositor->m_wlEventLoop, sample, nullptr);
        if (!timer || wl_event_source_timer_update(timer, SAMPLE_MS))
            throw std::runtime_error("edge-snap: timer failed");
        dprintf(fd, "=== edge-snap 0.5.4.3 loaded (edge drop + restore + animated theme preview + live blur enabled) ===\n");
        return {"edge-snap", "Native edge drop + restore on move", "local", "0.5.4.3"};
    } catch (...) { cleanup(); throw; }
}
APICALL EXPORT void PLUGIN_EXIT() {
    if (fd >= 0) dprintf(fd, "=== edge-snap unloaded ===\n");
    cleanup();
}
