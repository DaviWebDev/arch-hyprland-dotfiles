#pragma once
#include <string_view>
#define BRIDGE_COMMAND R"sh(case "${XDG_DATA_HOME:-}" in /*) data="$XDG_DATA_HOME";; *) data="$HOME/.local/share";; esac; exec /usr/bin/python3 "$data/hyprland-rebuild/plugins/csd-state-bridge/runner.py")sh"
inline constexpr std::string_view BRIDGE_CLASSES[] = {"steam"};
