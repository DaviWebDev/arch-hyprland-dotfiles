
// CSD State Bridge 0.5.1.1 -- explicitly selected X11 classes, Hyprland 0.57.2.
// Uses the exact message-hook signature from the user's hypr-xcsd source.
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/xwayland/XSurface.hpp>
#include <hyprland/src/xwayland/XWM.hpp>
#include <hyprland/src/xwayland/XWayland.hpp>
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowPresentation.hpp>
#include <hyprland/src/desktop/view/window/WindowMetadata.hpp>
#include <hyprland/src/desktop/view/window/WindowFullscreenPolicy.hpp>
#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/desktop/rule/windowRule/WindowRuleApplicator.hpp>
#include <hyprland/src/managers/fullscreen/FullscreenController.hpp>
#include <hyprland/src/layout/LayoutManager.hpp>
#include <hyprland/src/layout/supplementary/DragController.hpp>
#include <hyprland/src/layout/target/Target.hpp>
#include <hyprland/src/managers/input/InputManager.hpp>
#include <hyprland/src/managers/SeatManager.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <wayland-server-core.h>
#include <cstdio>
#include <cstdint>
#include <cstdlib>
#include <stdexcept>
#include <string>
#include <fcntl.h>
#include <unistd.h>
#include <sys/stat.h>
#include "bridge-command.hpp"
#include <algorithm>
#include <string_view>
#include <iterator>
#include <chrono>
static constexpr unsigned SYNC_MS = 50;

static HANDLE g_handle = nullptr;
static CFunctionHook* g_hook = nullptr;
static int g_fd = -1;
static PHLWINDOWREF g_dragWindow;
static CHyprSignalListener g_buttonListener, g_motionListener;
using Clock = std::chrono::steady_clock;
static constexpr double CLICK_RADIUS = 6.0;
static constexpr auto CLICK_TIME = std::chrono::milliseconds(400); // local gesture threshold, not request debounce
static bool g_leftPressed = false, g_pendingMove = false;
static Vector2D g_pressPos{}, g_lastClickPos{};
static Clock::time_point g_pressTime{}, g_lastClickTime{};
static PHLWINDOWREF g_pendingWindow, g_lastClickWindow;
static bool g_pendingMax = false, g_lastClickMax = false;
static xcb_client_message_event_t g_pendingEvent{};
static void clearPending() { g_pendingMove = false; g_pendingWindow.reset(); }
static void clearClick() { g_lastClickWindow.reset(); }
static double distanceSquared(const Vector2D& a, const Vector2D& b) {
    const auto d = a - b;
    return d.x * d.x + d.y * d.y;
}
static bool nativeMoveResize(xcb_client_message_event_t* e, bool fromMotion = false);
static constexpr uint32_t MR_MOVE = 8, MR_CANCEL = 11;
static constexpr uint32_t LEFT_BUTTON = 272;
static wl_event_source* g_timer = nullptr;
static constexpr const char* SIGNATURE =
    "CXWM::handleClientMessage(xcb_client_message_event_t*)";

static bool eligible(const PHLWINDOW& w) {
    return w && w->backend().isX11() && w->mapped() &&
        !w->backend().traits().overrideRedirect &&
        !w->metadata().title().empty() &&
        std::find(std::begin(BRIDGE_CLASSES), std::end(BRIDGE_CLASSES),
                  std::string_view(w->metadata().appID())) != std::end(BRIDGE_CLASSES);
}

// Restore Preencher through the existing Lua owner before native movement.
static bool isPreencher(const PHLWINDOW& w) {
    for (const auto& tag : w->m_ruleApplicator->m_tagKeeper.getTags())
        if (tag.starts_with("desktop-v5-max_")) return true;
    return false;
}

// A double click is inferred only from two distinct left presses that each
// received an explicit Steam move request. No decoration pixel guessing.
static void finishClick(const PHLWINDOW& w) {
    const auto now = Clock::now();
    const auto pos = g_pInputManager->getMouseCoordsInternal();
    if (!eligible(w) || w->isHidden()) { clearClick(); return; }
    const auto surf = w->resource();
    if (!surf || g_pSeatManager->m_state.pointerFocus.lock() != surf ||
        now - g_pressTime > CLICK_TIME || distanceSquared(pos, g_pressPos) > CLICK_RADIUS * CLICK_RADIUS ||
        isPreencher(w) != g_pendingMax || g_layoutManager->dragController()->target()) {
        clearClick(); return;
    }
    if (g_lastClickWindow.lock() == w && g_lastClickMax == g_pendingMax &&
        now - g_lastClickTime <= CLICK_TIME && distanceSquared(g_lastClickPos, g_pressPos) <= CLICK_RADIUS * CLICK_RADIUS) {
        clearClick();
        const auto modes = Fullscreen::controller()->getFullscreenModes(w);
        const auto t = w->layoutTarget();
        const int internal = static_cast<int>(modes.internal), client = static_cast<int>(modes.client);
        // A tagged custom maximum may also have native maximize set after reopening.
        // The patched desktop Lua owns restoration of this mixed state.
        if (!t || !t->floating() ||
            (g_pendingMax ? (internal < 0 || internal > 1 || client < 0 || client > 1) : (internal != 0 || client != 0))) {
            if (g_fd >= 0) dprintf(g_fd, "click: unsupported state internal=%d client=%d tag=%d\n", internal, client, static_cast<int>(g_pendingMax));
            return;
        }
        if (internal == 1 && g_fd >= 0) dprintf(g_fd, "click: mixed tagged maximize accepted\n");
        char address[32];
        snprintf(address, sizeof(address), "0x%llx", static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(w.get())));
        const std::string code = std::string("assert(type(windows_desktop_v4_max)=='function', 'desktop toggle unavailable'); windows_desktop_v4_max('") + address + "',true)";
        const auto result = HyprlandAPI::invokeHyprctlCommand("eval", code);
        if (g_fd >= 0) dprintf(g_fd, "click: double toggle eval=%s\n", result.c_str());
        if (eligible(w) && !w->isHidden() && isPreencher(w) != g_pendingMax) {
            w->backend().setMaximized(isPreencher(w));
            if (g_fd >= 0) dprintf(g_fd, "click: state changed to %s\n", isPreencher(w) ? "Preencher" : "floating");
        } else if (g_fd >= 0) dprintf(g_fd, "click: toggle not confirmed\n");
        return;
    }
    g_lastClickWindow = w;
    g_lastClickPos = g_pressPos;
    g_lastClickTime = now;
    g_lastClickMax = g_pendingMax;
    if (g_fd >= 0) dprintf(g_fd, "click: stationary move request; first click\n");
}

// No event cancellation, refocus, or keyboard interception. For actual drags,
// the release forwarding from the validated v0.5.0 is unchanged.
static void onDragButtonImpl(IPointer::SButtonEvent e, Event::SCallbackInfo& info) {
    if (e.button != LEFT_BUTTON) return;
    if (info.cancelled) { clearPending(); clearClick(); g_leftPressed = false; return; }
    if (e.state == WL_POINTER_BUTTON_STATE_PRESSED) {
        clearPending();
        g_leftPressed = true;
        g_pressTime = Clock::now();
        g_pressPos = g_pInputManager->getMouseCoordsInternal();
        return;
    }
    if (e.state == WL_POINTER_BUTTON_STATE_RELEASED) {
        const bool wasPressed = g_leftPressed;
        g_leftPressed = false;
        if (g_pendingMove) {
            const auto w = g_pendingWindow.lock();
            clearPending();
            if (wasPressed && w) finishClick(w); else clearClick();
            return; // no native grab was started; compositor delivers normal release
        }
        clearClick();
    }
    if (e.state != WL_POINTER_BUTTON_STATE_RELEASED || e.button != LEFT_BUTTON || !g_dragWindow || info.cancelled) return;
    const auto w = g_dragWindow.lock();
    const auto t = g_layoutManager->dragController()->target();
    g_dragWindow.reset();
    if (!w || !t || t->window() != w) return;
    const auto surf = w->resource();
    if (surf && g_pSeatManager->m_state.pointerFocus.lock() == surf) {
        g_pSeatManager->sendPointerButton(e.timeMs, e.button, WL_POINTER_BUTTON_STATE_RELEASED);
        if (g_fd >= 0) dprintf(g_fd, "drag: release forwarded\n");
    } else if (g_fd >= 0) dprintf(g_fd, "drag: release not forwarded (focus changed)\n");
}

static void onDragButton(IPointer::SButtonEvent e, Event::SCallbackInfo& info) {
    try { onDragButtonImpl(e, info); } catch (...) {
        clearPending(); clearClick(); g_leftPressed = false;
        if (g_fd >= 0) dprintf(g_fd, "click: button handler exception\n");
    }
}

static void onPendingMotion(Vector2D, Event::SCallbackInfo& info) {
    if (!g_pendingMove) return;
    try {
        if (info.cancelled || !g_leftPressed || !g_pInputManager->hasHeldButtons() || !g_pendingWindow.lock()) {
            clearPending(); clearClick(); return;
        }
        if (distanceSquared(g_pInputManager->getMouseCoordsInternal(), g_pressPos) <= CLICK_RADIUS * CLICK_RADIUS) return;
        auto event = g_pendingEvent;
        clearPending(); clearClick();
        if (g_fd >= 0) dprintf(g_fd, "click: movement threshold reached; native drag\n");
        nativeMoveResize(&event, true);
    } catch (...) {
        clearPending(); clearClick();
        if (g_fd >= 0) dprintf(g_fd, "click: motion handler exception\n");
    }
}

static bool nativeMoveResize(xcb_client_message_event_t* e, bool fromMotion) {
    if (!e || e->format != 32 || e->type != HYPRATOMS["_NET_WM_MOVERESIZE"]) return false;
    for (const auto& w : Desktop::windowState()->windows()) {
        if (!eligible(w) || w->isHidden() || static_cast<xcb_window_t>(w->backend().clientID().id) != e->window) continue;
        const auto dir = e->data.data32[2];
        const auto button = e->data.data32[3];
        if (g_fd >= 0) dprintf(g_fd, "drag: xid=0x%x dir=%u button=%u held=%d\n", static_cast<unsigned>(e->window), dir, button, static_cast<int>(g_pInputManager->hasHeldButtons()));
        const auto& dc = g_layoutManager->dragController();
        if (dir == MR_CANCEL) {
            if (g_pendingMove && g_pendingWindow.lock() == w) {
                clearPending(); clearClick();
                return true;
            }
            if (const auto t = dc->target(); t && t->window() == w && g_dragWindow.lock() == w) {
                g_layoutManager->endDragTarget();
                g_dragWindow.reset();
                if (g_fd >= 0) dprintf(g_fd, "drag: canceled by client\n");
                return true;
            }
            return false;
        }
        if (dir > MR_MOVE) return false; // keyboard operations unchanged
        const bool resizing = dir < MR_MOVE;
        const auto modes = Fullscreen::controller()->getFullscreenModes(w);
        const auto target = w->layoutTarget();
        const bool preencher = isPreencher(w);
        // Resize only normal floating windows; move can also restore Preencher.
        if (resizing && preencher) {
            if (g_fd >= 0) dprintf(g_fd, "resize: skipped (Preencher)\n");
            return false;
        }
        // Accept mixed native/custom maximize only for tagged Preencher.
        // Native fullscreen (2/3) and untagged native maximize remain untouched.
        const int internal = static_cast<int>(modes.internal), client = static_cast<int>(modes.client);
        if (!target || !target->floating() ||
            (preencher ? (internal < 0 || internal > 1 || client < 0 || client > 1) : (internal != 0 || client != 0))) {
            if (g_fd >= 0) dprintf(g_fd, "drag: skipped (unsupported state) internal=%d client=%d tag=%d\n", internal, client, static_cast<int>(preencher));
            return false;
        }
        if (internal == 1 && g_fd >= 0) dprintf(g_fd, "drag: mixed tagged maximize accepted\n");
        if (dc->target() || !g_pInputManager->hasHeldButtons() || (button != 0 && button != 1)) {
            if (g_fd >= 0) dprintf(g_fd, "drag: skipped (busy/no held button/unsupported button)\n");
            return false;
        }
        // Require pointer focus to match the requesting window. Do not refocus.
        const auto surf = w->resource();
        if (!surf || g_pSeatManager->m_state.pointerFocus.lock() != surf) {
            if (g_fd >= 0) dprintf(g_fd, "drag: skipped (pointer focus mismatch)\n");
            return false;
        }
        // Steam sends move requests even on a stationary press. Wait until
        // the pointer has actually moved before restoring or starting a grab.
        // Other explicitly enabled classes retain the v0.5.0 behavior.
        if (!fromMotion && !resizing && button == 1 && g_leftPressed && w->metadata().appID() == "steam") {
            if (g_pendingMove) {
                if (g_pendingWindow.lock() == w) return true; // duplicate within this press
                clearPending(); clearClick();
            }
            if (distanceSquared(g_pInputManager->getMouseCoordsInternal(), g_pressPos) <= CLICK_RADIUS * CLICK_RADIUS) {
                g_pendingEvent = *e;
                g_pendingWindow = w;
                g_pendingMax = preencher;
                g_pendingMove = true;
                if (g_fd >= 0) dprintf(g_fd, "click: move request armed\n");
                return true;
            }
            clearClick();
        }
        if (preencher) {
            // Keep the existing Lua function responsible for tags, stored normal
            // geometry and persistence. Do not launch a helper or wait on IPC.
            const auto before = target->position();
            const auto mouse = g_pInputManager->getMouseCoordsInternal();
            const auto oldSize = before.size();
            if (oldSize.x <= 0 || oldSize.y <= 0) return false;
            const double fraction = std::clamp(static_cast<double>((mouse.x - before.pos().x) / oldSize.x), 0.0, 1.0);
            const double yOffset = std::max(0.0, static_cast<double>(mouse.y - before.pos().y));
            char address[32];
            snprintf(address, sizeof(address), "0x%llx", static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(w.get())));
            const std::string code = std::string("assert(type(windows_desktop_v4_max)=='function', 'desktop restore unavailable'); windows_desktop_v4_max('") + address + "',true)";
            const auto result = HyprlandAPI::invokeHyprctlCommand("eval", code);
            if (g_fd >= 0) dprintf(g_fd, "drag: Preencher restore eval=%s\n", result.c_str());
            // Revalidate after Lua dispatches, which may cause window events.
            if (!eligible(w) || w->isHidden() || isPreencher(w) || w->layoutTarget() != target || !target->floating()) {
                if (g_fd >= 0) dprintf(g_fd, "drag: restore not confirmed; stopped\n");
                return true;
            }
            const auto restoredModes = Fullscreen::controller()->getFullscreenModes(w);
            if (static_cast<int>(restoredModes.internal) != 0 || static_cast<int>(restoredModes.client) != 0) return true;
            const auto size = target->position().size();
            if (size.x <= 0 || size.y <= 0) return true;
            // Horizontal proportional anchor; keep the vertical titlebar offset.
            const auto pointer = g_pInputManager->getMouseCoordsInternal();
            const Vector2D anchor{fraction * size.x, std::clamp(yOffset, 0.0, std::max(0.0, static_cast<double>(size.y) - 1.0))};
            target->setPositionGlobal(CBox{pointer - anchor, size});
            w->backend().setMaximized(false);
            if (dc->target() || !g_pInputManager->hasHeldButtons()) return true;
            if (g_fd >= 0) dprintf(g_fd, "drag: Preencher restored and anchored\n");
        }
        // EWMH directions 0..7, clockwise from the top-left corner.
        static constexpr Layout::eRectCorner corners[8] = {
            Layout::CORNER_TOPLEFT, Layout::CORNER_TOP, Layout::CORNER_TOPRIGHT, Layout::CORNER_RIGHT,
            Layout::CORNER_BOTTOMRIGHT, Layout::CORNER_BOTTOM, Layout::CORNER_BOTTOMLEFT, Layout::CORNER_LEFT,
        };
        if (resizing)
            g_layoutManager->beginDragTarget(target, MBIND_RESIZE, corners[dir], false);
        else
            g_layoutManager->beginDragTarget(target, MBIND_MOVE, std::nullopt, false);
        if (const auto t = dc->target(); t && t->window() == w) {
            g_dragWindow = w;
            if (g_fd >= 0) dprintf(g_fd, "%s: started dir=%u\n", resizing ? "resize" : "drag", dir);
            return true;
        }
        if (g_fd >= 0) dprintf(g_fd, "drag: native controller rejected request\n");
        return preencher;
    }
    return false;
}

// The desktop Lua owns the geometry. Report its logical state, not just
// Hyprland's fullscreen bits, which are deliberately 0/0 in Preencher.
static int syncState(void*) {
    try {
        for (const auto& w : Desktop::windowState()->windows()) {
            if (!eligible(w) || w->isHidden()) continue;
            const auto modes = Fullscreen::controller()->getFullscreenModes(w);
            if (static_cast<int>(modes.client) >= 2 || static_cast<int>(modes.internal) >= 2) continue;
            bool max = modes.client == Fullscreen::FSMODE_MAXIMIZED || modes.internal == Fullscreen::FSMODE_MAXIMIZED;
            for (const auto& tag : w->m_ruleApplicator->m_tagKeeper.getTags())
                if (tag.starts_with("desktop-v5-max_")) { max = true; break; }
            w->backend().setMaximized(max);
        }
    } catch (...) {
        if (g_fd >= 0) dprintf(g_fd, "bridge: state sync failed\n");
    }
    if (g_timer) wl_event_source_timer_update(g_timer, SYNC_MS);
    return 0;
}

// Intercept only pure maximize messages for selected titled, managed X11 windows.
// Mixed fullscreen/other-state requests and all other clients go untouched.
static bool forwardRequest(xcb_client_message_event_t* e, bool minimize) {
    if (g_fd < 0 || !e || e->format != 32) return false;
    const char* action = nullptr;
    if (minimize) {
        if (e->type != HYPRATOMS["WM_CHANGE_STATE"] || e->data.data32[0] != 3) return false;
        action = "minimize";
    } else {
        if (e->type != HYPRATOMS["_NET_WM_STATE"]) return false;
        const auto a = e->data.data32[1], b = e->data.data32[2];
        const auto vert = HYPRATOMS["_NET_WM_STATE_MAXIMIZED_VERT"], horz = HYPRATOMS["_NET_WM_STATE_MAXIMIZED_HORZ"];
        if (!vert || !horz) return false;
        // Only handle the paired request observed in the trace. Single-axis
        // maximization is a separate operation and remains with Hyprland.
        if (!((a == vert && b == horz) || (a == horz && b == vert))) return false;
        switch (e->data.data32[0]) {
            case 0: action = "restore"; break;
            case 1: action = "maximize"; break;
            case 2: action = "toggle"; break;
            default: return false;
        }
    }
    for (const auto& w : Desktop::windowState()->windows()) {
        if (!eligible(w) || w->isHidden() || static_cast<xcb_window_t>(w->backend().clientID().id) != e->window) continue;
        if (g_pendingWindow.lock() == w) clearPending();
        if (g_lastClickWindow.lock() == w) clearClick();
        char address[32], stable[32];
        snprintf(address, sizeof(address), "0x%llx", static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(w.get())));
        snprintf(stable, sizeof(stable), "%llx", static_cast<unsigned long long>(w->metadata().stableID()));
        const std::string command = std::string(BRIDGE_COMMAND) + " " + address + " " + stable + " " + action;
        const auto result = HyprlandAPI::invokeHyprctlCommand("dispatch", "hl.dsp.exec_cmd([==[" + command + "]==])");
        dprintf(g_fd, "%s xid=0x%x address=%s stable=%s dispatch=%s\n", action,
                static_cast<unsigned>(e->window), address, stable, result.c_str());
        // Never process the same maximize request in both the native and custom engines.
        return true;
    }
    return false;
}

using Original = void (*)(void*, xcb_client_message_event_t*);
static void observe(void* self, xcb_client_message_event_t* e) {
    try { if (nativeMoveResize(e)) return; } catch (...) {
        if (g_fd >= 0) dprintf(g_fd, "drag: exception\n");
    }
    try { if (forwardRequest(e, false)) return; } catch (...) {
        if (g_fd >= 0) dprintf(g_fd, "bridge: exception while forwarding maximize\n");
    }
    reinterpret_cast<Original>(g_hook->m_original)(self, e);
    try { forwardRequest(e, true); } catch (...) {
        if (g_fd >= 0) dprintf(g_fd, "bridge: exception while forwarding minimize\n");
    }
}

static void closeLog() {
    if (const auto w = g_dragWindow.lock()) {
        if (const auto t = g_layoutManager->dragController()->target(); t && t->window() == w)
            g_layoutManager->endDragTarget();
    }
    g_dragWindow.reset();
    g_buttonListener.reset();
    g_motionListener.reset();
    clearPending(); clearClick(); g_leftPressed = false;
    if (g_timer) { wl_event_source_remove(g_timer); g_timer = nullptr; }
    if (g_fd >= 0) {
        close(g_fd);
        g_fd = -1;
    }
}

APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    g_handle = handle;
    if (std::string(__hyprland_api_get_hash()) != __hyprland_api_get_client_hash())
        throw std::runtime_error("csd-state-bridge: Hyprland ABI mismatch");
    try {
        const char* dir = getenv("XDG_RUNTIME_DIR");
        if (!dir || !*dir)
            throw std::runtime_error("csd-state-bridge: XDG_RUNTIME_DIR missing");
        const auto path = std::string(dir) + "/csd-state-bridge-v0511.log";
        g_fd = open(path.c_str(), O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
        if (g_fd < 0)
            throw std::runtime_error("csd-state-bridge: cannot open log");
        struct stat st {};
        if (fstat(g_fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != getuid())
            throw std::runtime_error("csd-state-bridge: unsafe log file");
        const auto matches = HyprlandAPI::findFunctionsByName(g_handle, "handleClientMessage");
        const SFunctionMatch* found = nullptr;
        for (const auto& m : matches) {
            if (m.demangled != SIGNATURE)
                continue;
            if (found)
                throw std::runtime_error("csd-state-bridge: ambiguous hook");
            found = &m;
        }
        if (!found)
            throw std::runtime_error("csd-state-bridge: exact hook not found");
        g_hook = HyprlandAPI::createFunctionHook(g_handle, found->address, reinterpret_cast<void*>(&observe));
        if (!g_hook || !g_hook->hook())
            throw std::runtime_error("csd-state-bridge: hook installation failed");
        g_buttonListener = Event::bus()->m_events.input.mouse.button.listen(onDragButton);
        g_motionListener = Event::bus()->m_events.input.mouse.move.listen(onPendingMotion);
        g_timer = wl_event_loop_add_timer(g_pCompositor->m_wlEventLoop, syncState, nullptr);
        if (!g_timer || wl_event_source_timer_update(g_timer, SYNC_MS) != 0)
            throw std::runtime_error("csd-state-bridge: cannot start state sync timer");
        dprintf(g_fd, "=== csd-state-bridge v0.5.1.1 loaded ===\n");
        return {"csd-state-bridge", "Selected X11 state bridge + move/resize/double-click", "local", "0.5.1.1"};
    } catch (...) {
        closeLog();
        g_hook = nullptr;
        throw;
    }
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (g_fd >= 0)
        dprintf(g_fd, "=== csd-state-bridge unloaded ===\n");
    closeLog();
    // Hyprland removes registered hooks on unload, as in the original plugin.
    g_hook = nullptr;
}
