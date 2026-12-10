local function xdg_home(name, suffix)
    local path = os.getenv(name)
    if path and path:sub(1, 1) == "/" then return path end
    return assert(os.getenv("HOME"), "HOME is required") .. suffix
end

local function shell_quote(value)
    return "'" .. value:gsub("'", "'\\''") .. "'"
end

local config = xdg_home("XDG_CONFIG_HOME", "/.config") .. "/hypr"
local data = xdg_home("XDG_DATA_HOME", "/.local/share") .. "/hyprland-rebuild"

local function load_plugin(relative_path)
    local path = data .. "/plugins/" .. relative_path
    local file = io.open(path, "rb")
    if file then
        file:close()
        hl.plugin.load(path)
    end
end

return {
    config = config,
    data = data,
    desktop_command = "/usr/bin/python3 " .. shell_quote(config .. "/custom/scripts/windows-desktop.py") .. " acao",
    load_plugin = load_plugin,
}
