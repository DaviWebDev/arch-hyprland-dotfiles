#pragma once
#include <cstdlib>
#include <string>

inline std::string edgeSnapPreviewPalettePath() {
    constexpr auto suffix = "/quickshell/user/generated/colors.json";
    if (const auto* state = std::getenv("XDG_STATE_HOME"); state && state[0] == '/')
        return std::string(state) + suffix;
    if (const auto* home = std::getenv("HOME"); home && home[0] == '/')
        return std::string(home) + "/.local/state" + suffix;
    return {};
}

#define PREVIEW_PALETTE_PATH (edgeSnapPreviewPalettePath().c_str())
