-- This file sources other files in `hyprland` and `custom` folders
-- You wanna add your stuff in files in `custom`

-- Internal stuff --
require("hyprland.lib")
require("hyprland.services")

-- Environment variables --
require("hyprland.env")
if is_file_exists(HOME .. "/.config/hypr/custom/env.lua") then
    require("custom.env")
end

-- Default configurations --
require("hyprland.execs")
require("hyprland.general")
require("hyprland.rules")
require("hyprland.colors")
require("hyprland.keybinds")

-- Custom configurations --
if is_file_exists(HOME .. "/.config/hypr/custom/execs.lua") then
    require("custom.execs")
end
if is_file_exists(HOME .. "/.config/hypr/custom/general.lua") then
    require("custom.general")
end
if is_file_exists(HOME .. "/.config/hypr/custom/rules.lua") then
    require("custom.rules")
end
if is_file_exists(HOME .. "/.config/hypr/custom/keybinds.lua") then
    require("custom.keybinds")
end

-- nwg-displays support --
if is_file_exists(HOME .. "/.config/hypr/workspaces.lua") then
    require("workspaces")
end
if is_file_exists(HOME .. "/.config/hypr/monitors.lua") then
    require("monitors")
end

-- Shell overrides --
require("hyprland.shellOverrides.main")
-- BEGIN end4-install ABNT2
hl.config({ input = {
    kb_layout = "br",
    kb_model = "abnt2",
    kb_variant = "",
    kb_options = "",
} })
-- END end4-install ABNT2 --

-- Begin Monitor position --
hl.monitor({ output = "DVI-D-1", mode = "1920x1080@60", position = "0x0", scale = 1 })
hl.monitor({ output = "HDMI-A-1", mode = "1920x1080@60", position = "-1920x-1000", scale = 1 })         
-- END Monitor position --

-- BEGIN mpvpaper --
hl.on("hyprland.start", function()
    hl.exec_cmd('mpvpaper -o "no-audio loop hwdec=auto" ALL ~/Videos/wallpapers/meu_video.mp4')
end)
-- END mpvpaper --

-- BEGIN Kitty Decoration --
hl.config({
    decoration = {
        blur = {
            enabled = true,
            size = 2,
            passes = 2,
        },
    },
})
-- END kitty Decoration --

-- BEGIN WINDOWS-DESKTOP (configurar-janelas.py)
dofile("/home/Davi/.config/hypr/custom/windows-desktop.lua")
-- END WINDOWS-DESKTOP (configurar-janelas.py)

-- BEGIN HYPRTAB-DESKTOP (consolidar-hyprtab.py)
dofile("/home/Davi/.config/hypr/custom/hyprtab-desktop.lua")
-- END HYPRTAB-DESKTOP (consolidar-hyprtab.py)

-- INICIO plugins locais de janelas (gerenciado)
hl.on("hyprland.start", function() hl.exec_cmd("/usr/bin/python3 /home/Davi/.local/share/hyprland-rebuild/autoload/iniciar.py --iniciar 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947") end)
-- FIM plugins locais de janelas (gerenciado)

-- INICIO splash de sessao (gerenciado)
hl.window_rule({name="window-control-steam-min", match={class="^steam$",title="^Steam$",xwayland=true}, min_size="480 300"})
hl.on("hyprland.start", function() hl.exec_cmd("/usr/bin/python3 /home/Davi/.local/share/hyprland-rebuild/window-control/menu-layouts-quickshell.py --splash") end)
hl.on("hyprland.start", function() hl.exec_cmd("/usr/bin/python3 /home/Davi/.local/share/hyprland-rebuild/window-control/snap-layout-apply.py --load-resize-sync /home/Davi/.local/share/hyprland-rebuild/plugins/snap-layout-resize-sync/snap-layout-resize-sync.so 11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947") end) -- Window Control Resize Sync
-- FIM splash de sessao (gerenciado)
