#pragma once
#define EDGE_COMMAND R"sh(case "${XDG_DATA_HOME:-}" in /*) data="$XDG_DATA_HOME";; *) data="$HOME/.local/share";; esac; exec /usr/bin/python3 "$data/hyprland-rebuild/plugins/edge-snap/runner.py")sh"
