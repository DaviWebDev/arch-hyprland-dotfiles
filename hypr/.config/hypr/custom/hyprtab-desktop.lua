local config_home = os.getenv("XDG_CONFIG_HOME")
if not config_home or config_home:sub(1, 1) ~= "/" then config_home = os.getenv("HOME") .. "/.config" end
local paths = dofile(config_home .. "/hypr/custom/window-control-paths.lua")
local helper = paths.desktop_command

-- Hyprtab 0.3.0, patch de renderização para Hyprland 0.57.2.
-- O carregador nativo gerencia o plugin; o callback resolve a função a cada uso.
paths.load_plugin("hyprtab/hyprtab.so")
local function switch(direction)
    local ns = rawget(hl.plugin, "hyprtab")
    local fn = type(ns) == "table" and rawget(ns, direction)
    if type(fn) == "function" then
        local ok = pcall(fn)
        if ok then return end
    end
    -- Fallback para o alternador desktop v3/v4, inclusive após unload.
    hl.dispatch(hl.dsp.exec_cmd(helper .. " alternar"))
end
hl.unbind("ALT + Tab")
hl.unbind("ALT + SHIFT + Tab")
hl.bind("ALT + Tab", function() switch("next") end, {description = "Hyprtab: próxima janela"})
hl.bind("ALT + SHIFT + Tab", function() switch("prev") end, {description = "Hyprtab: janela anterior"})

-- BEGIN DESKTOP-V5 OMARCHY TEST
paths.load_plugin("omarchy-titlebars/titlebars.so")
local bars = hl.plugin.hyprbars
if bars and type(bars.add_button) == "function" then
  hl.window_rule({name="omarchy-semaforo-csd",match={class="negative:^(?:kitty|org\\.kde\\.konsole|konsole|foot|brave\\-browser)$"},["hyprbars:no_bar"]="csd"})
  hl.window_rule({name="omarchy-semaforo-pip",match={title="(?i).*picture.in.picture.*"},["hyprbars:no_bar"]=true})
  hl.config({plugin={hyprbars={
    enabled=true, bar_height=26, bar_color="rgb(30323a)",
    bar_color_inactive="rgb(262830)", col={text="rgb(d7d8df)"},
    bar_text_size=11, bar_text_align="center", bar_buttons_alignment="left",
    bar_padding=8, bar_button_padding=7, bar_part_of_window=true,
    bar_precedence_over_border=true, button_rounding=-1, icon_on_hover=true,
    on_double_click=helper .. " alternar-max %WINDOW%"
  }}})
  bars.add_button({bg_color="rgb(ff5f57)",fg_color="rgb(352b25)",size=12,icon="×",action="hyprctl dispatch 'hl.dsp.window.close({window=\"address:%WINDOW%\"})'"})
  bars.add_button({bg_color="rgb(febc2e)",fg_color="rgb(352b25)",size=12,icon="−",action=helper .. " minimizar %WINDOW%"})
  bars.add_button({bg_color="rgb(28c840)",fg_color="rgb(352b25)",size=12,icon="+",action=helper .. " alternar-max %WINDOW%"})
end
-- END DESKTOP-V5 OMARCHY TEST
