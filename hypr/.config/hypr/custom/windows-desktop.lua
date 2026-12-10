local config_home = os.getenv("XDG_CONFIG_HOME")
if not config_home or config_home:sub(1, 1) ~= "/" then config_home = os.getenv("HOME") .. "/.config" end
local paths = dofile(config_home .. "/hypr/custom/window-control-paths.lua")
local helper = paths.desktop_command

-- Gerado por configurar-janelas.py; carregado depois dos shellOverrides.
hl.config({
    general = { resize_on_border = true, border_size = 2, gaps_in = 8, gaps_out = 20,
        snap = { enabled = true, monitor_gap = 0, window_gap = 0, respect_gaps = false } },
    input = { follow_mouse = 0, float_switch_override_focus = 0, focus_on_close = 2 },
    misc = { float_force_onscreen = 1, new_float_force_onscreen = 2, enable_swallow = false },
})
-- Novas janelas normais flutuam; menus layer-shell não são janelas normais.
hl.window_rule({ name = "desktop-float", match = { class = ".+" }, float = true })
hl.window_rule({ name = "desktop-remember-size", match = { float = true }, persistent_size = false })
-- Preserva as regras originais de diálogos, PiP e as cores/animações.

hl.unbind("SUPER + LEFT")
hl.unbind("SUPER + Left")
hl.unbind("SUPER + left")
hl.bind("SUPER + Left", hl.dsp.exec_cmd(helper .. " encaixar-esquerda"), { description = "Desktop: Encaixar à esquerda" })
hl.unbind("SUPER + RIGHT")
hl.unbind("SUPER + Right")
hl.unbind("SUPER + right")
hl.bind("SUPER + Right", hl.dsp.exec_cmd(helper .. " encaixar-direita"), { description = "Desktop: Encaixar à direita" })
hl.unbind("SUPER + UP")
hl.unbind("SUPER + Up")
hl.unbind("SUPER + up")
hl.bind("SUPER + Up", hl.dsp.exec_cmd(helper .. " maximizar"), { description = "Desktop: Maximizar" })
hl.unbind("SUPER + DOWN")
hl.unbind("SUPER + Down")
hl.unbind("SUPER + down")
hl.bind("SUPER + Down", hl.dsp.exec_cmd(helper .. " reduzir"), { description = "Desktop: Restaurar ou minimizar" })
hl.unbind("SHIFT + SUPER + DOWN")
hl.unbind("SHIFT + SUPER + Down")
hl.unbind("SHIFT + SUPER + down")
hl.unbind("SUPER + SHIFT + DOWN")
hl.unbind("SUPER + SHIFT + Down")
hl.unbind("SUPER + SHIFT + down")
hl.bind("SUPER + SHIFT + Down", hl.dsp.exec_cmd(helper .. " restaurar"), { description = "Desktop: Restaurar minimizada" })
hl.unbind("SHIFT + SUPER + LEFT")
hl.unbind("SHIFT + SUPER + Left")
hl.unbind("SHIFT + SUPER + left")
hl.unbind("SUPER + SHIFT + LEFT")
hl.unbind("SUPER + SHIFT + Left")
hl.unbind("SUPER + SHIFT + left")
hl.bind("SUPER + SHIFT + Left", hl.dsp.exec_cmd(helper .. " monitor-esquerda"), { description = "Desktop: Mover ao monitor esquerdo" })
hl.unbind("SHIFT + SUPER + RIGHT")
hl.unbind("SHIFT + SUPER + Right")
hl.unbind("SHIFT + SUPER + right")
hl.unbind("SUPER + SHIFT + RIGHT")
hl.unbind("SUPER + SHIFT + Right")
hl.unbind("SUPER + SHIFT + right")
hl.bind("SUPER + SHIFT + Right", hl.dsp.exec_cmd(helper .. " monitor-direita"), { description = "Desktop: Mover ao monitor direito" })
hl.unbind("SUPER + D")
hl.unbind("SUPER + d")
hl.bind("SUPER + D", hl.dsp.exec_cmd(helper .. " desktop"), { description = "Desktop: Mostrar/restaurar área de trabalho" })
hl.unbind("ALT + F4")
hl.unbind("ALT + f4")
hl.bind("ALT + F4", hl.dsp.exec_cmd(helper .. " fechar"), { description = "Desktop: Fechar janela" })
hl.unbind("ALT + TAB")
hl.unbind("ALT + Tab")
hl.unbind("ALT + tab")
hl.bind("ALT + Tab", hl.dsp.exec_cmd(helper .. " alternar"), { description = "Desktop: Alternar janelas" })

local f = io.open(paths.config .. "/custom/windows-desktop-bars.lua", "r")
if f then f:close(); dofile(paths.config .. "/custom/windows-desktop-bars.lua") end


-- BEGIN WINDOWS-DESKTOP GEOMETRY V2
-- Alt+Tab: comportamento testado pelo usuário.
hl.unbind("ALT + Tab")
hl.bind("ALT + Tab", hl.dsp.exec_cmd(helper .. " alternar"), {description = "Desktop: Alternar entre monitores"})

-- Persistência conservadora: aplicativos principais, não diálogos genéricos.
local path = paths.data .. "/windows-desktop/geometria.tsv"
local classes = {
    ["kitty"]=true,
    ["brave-browser"]=true, ["brave"]=true, ["org.kde.konsole"]=true,
    ["org.kde.dolphin"]=true, ["dolphin"]=true, ["konsole"]=true,
    ["code"]=true, ["code-oss"]=true, ["vscodium"]=true,
    ["firefox"]=true, ["chromium"]=true, ["google-chrome"]=true,
    ["org.kde.kate"]=true, ["org.kde.okular"]=true,
}
local records, pending = {}, {}
local function record_key(c,m) return c .. "\t" .. m end
local function key(w)
    if not w or not w.floating or w.pinned or not w.workspace or w.workspace.special then return nil end
    local c = string.lower(w.initial_class or w.class or "")
    if not classes[c] then return nil end
    local t = string.lower(w.initial_title or "")
    for _,s in ipairs({"open file", "save as", "select a file", "open folder", "file upload", "picture-in-picture", "picture in picture", "settings", "preferences", "abrir arquivo", "salvar como", "selecionar arquivo", "configurações"}) do
        if t:find(s,1,true) then return nil end
    end
    return c
end
local function area(m)
    if not m then return nil end
    local r = m.reserved or {}
    local width, height = m.width, m.height
    if not width or not height then return nil end
    local transform = m.transform or 0
    if transform == 1 or transform == 3 or transform == 5 or transform == 7 then width,height=height,width end
    local scale = m.scale or 1
    local x=(m.x or m.position.x)+(r.left or 0)+6
    local y=(m.y or m.position.y)+(r.top or 0)+6
    return x,y,width/scale-(r.left or 0)-(r.right or 0)-12,height/scale-(r.top or 0)-(r.bottom or 0)-12
end
local function load_records()
    local f=io.open(path,"r")
    if not f then return end
    for line in f:lines() do
        local c,m,x,y,w,h,fs=line:match("^([^\t]+)\t([^\t]+)\t(-?%d+)\t(-?%d+)\t(%d+)\t(%d+)\t([01])$")
        if c and classes[c] then records[record_key(c,m)]={c=c,m=m,x=tonumber(x),y=tonumber(y),w=tonumber(w),h=tonumber(h),fs=tonumber(fs)} end
    end
    f:close()
end
local function save_records()
    local tmp=path..".tmp"
    local f=io.open(tmp,"w")
    if not f then return end
    for _,r in pairs(records) do
        f:write(string.format("%s\t%s\t%d\t%d\t%d\t%d\t%d\n",r.c,r.m,r.x,r.y,r.w,r.h,r.fs))
    end
    if f:close() then os.rename(tmp,path) else os.remove(tmp) end
end

-- BEGIN DESKTOP-V5 PILOTO ESTADO
-- Brave: bloquear apenas a maximização pedida pelo cliente, não o F11.
-- Regras estáticas exigem uma janela criada depois do reload.
hl.window_rule({name="desktop-v5-brave-maximize",match={class="^brave-browser$"},suppress_event="maximize"})
-- Steam: Preencher controlado pelo motor; bloquear somente maximize nativo.
hl.window_rule({name="desktop-v5-steam-maximize",match={class="^steam$",initial_title="^Steam$"},suppress_event="maximize"})
-- Piloto: sincronizar o fullscreen real, sem usar 0/1 para Preencher.
hl.window_rule({name="desktop-v5-brave-sync",match={class="^brave-browser$"},sync_fullscreen=true})
-- A tag estática pertence à janela, não ao monitor nem à classe.
-- Guarda a caixa de restauração relativa à área v4, inclusive após reload.
local normal_boxes = {}
local v5_prefix = "desktop-v5-max_"
-- Motor independente global; guardas de fake_max e persistência permanecem.
local function v5_pilot(w)
    return w ~= nil
end
local function v5_box(w)
    if not v5_pilot(w) or not w.monitor then return nil end
    for _,tag in ipairs(w.tags or {}) do
        local x,y,ww,hh=tag:match("^desktop%-v5%-max_(-?%d+)_(-?%d+)_(%d+)_(%d+)$")
        if x then return {m=w.monitor.name,x=tonumber(x),y=tonumber(y),w=tonumber(ww),h=tonumber(hh)} end
    end
end
local function v5_untag(w)
    for _,tag in ipairs(w.tags or {}) do
        if tag:sub(1,#v5_prefix)==v5_prefix then
            hl.dispatch(hl.dsp.window.tag({window="address:"..w.address,tag="-"..tag}))
        end
    end
end
local function v5_tag(w,x,y,ww,hh)
    v5_untag(w)
    local tag=string.format("%s%d_%d_%d_%d",v5_prefix,math.floor(x),math.floor(y),math.floor(ww),math.floor(hh))
    hl.dispatch(hl.dsp.window.tag({window="address:"..w.address,tag="+"..tag}))
end
local function is_fake(w)
    return w and (w.fullscreen or 0)==0 and (w.fullscreen_client==1 or ((w.fullscreen_client or 0)==0 and v5_box(w)~=nil))
end
-- END DESKTOP-V5 PILOTO ESTADO
local function set_state(id,client)
    hl.dispatch(hl.dsp.window.fullscreen_state({window=id,internal=0,client=client,action="set",layout_aware=false}))
end
local function set_box(id,x,y,ww,hh)
    hl.dispatch(hl.dsp.window.resize({window=id,x=math.floor(ww),y=math.floor(hh),relative=false}))
    hl.dispatch(hl.dsp.window.move({window=id,x=math.floor(x),y=math.floor(y),relative=false}))
end
-- BEGIN DESKTOP-V5 GEOMETRY TEST
-- area() continua sendo a referência dos registros v4, para não deslocar
-- as posições flutuantes já salvas. O encaixe de conteúdo é separado.
local v5_bar_classes = {["brave-browser"]=true, ["kitty"]=true, ["org.kde.konsole"]=true, ["konsole"]=true, ["foot"]=true, ["org.kde.dolphin"]=true, ["dolphin"]=true}
local function v5_max_box_legacy(w)
    local x,y,ww,hh=area(w.monitor)
    if not x then return nil end
    local c=string.lower(w.class or "")
    -- Apenas classes já identificadas com Omarchy. Não deduzir CSD de nome
    -- de decoração: hyprctl decorations não informa se ela está visível.
    if not v5_bar_classes[c] then return x,y,ww,hh end
    local title=string.lower(w.title or "")
    -- A reserva depende da configuração atual, não da presença do plugin.
    local enabled=hl.get_config("plugin.hyprbars.enabled")
    local height=hl.get_config("plugin.hyprbars.bar_height")
    assert(type(enabled)=="boolean" and type(height)=="number" and height>=0,
           "desktop: configuração Omarchy inválida")
    local bar=(not enabled or title:match("picture.in.picture")) and 0 or height
    local border=2
    -- Remove os 6 px de margem v4 de cada lado; reserva somente decoração.
    return x-6+border,y-6+border+bar,ww+12-2*border,hh+12-2*border-bar
end
-- BEGIN RESERVA INDIVIDUAL V5
local function v5_max_box(w)
    local x,y,ww,hh=area(w.monitor)
    if not x then return nil end
    local bar=hl.plugin.hyprbars.reserved_height(w.address)
    -- nil não significa zero: preservar o cálculo anterior quando indisponível.
    if type(bar)~="number" or bar<0 or bar~=math.floor(bar) then
        return v5_max_box_legacy(w)
    end
    local border=2
    return x-6+border,y-6+border+bar,ww+12-2*border,hh+12-2*border-bar
end
-- END RESERVA INDIVIDUAL V5
-- BEGIN MARGEM PREENCHER
-- Margem (px) em volta da janela somente no estado Preencher.
local MARGEM_PREENCHER = 10
do
    local v5_max_box_sem_margem = v5_max_box
    v5_max_box = function(w)
        local x,y,ww,hh = v5_max_box_sem_margem(w)
        if not x then return nil end
        local m = MARGEM_PREENCHER
        return x+m, y+m, ww-2*m, hh-2*m
    end
end
-- END MARGEM PREENCHER
-- END DESKTOP-V5 GEOMETRY TEST

local function fake_max(w, toggle)
    if not w or not w.floating or not w.monitor or w.pinned then return end
    if (w.fullscreen or 0)>=2 or (w.fullscreen_client or 0)>=2 then return end
    local id="address:"..w.address
    local x,y,ww,hh=area(w.monitor)
    if not x or ww<300 or hh<200 then return end
    local c=key(w)
    local r=c and records[record_key(c,w.monitor.name)] or nil
    -- Native maximize (1) is not real fullscreen (2/3, rejected above).
    -- A persisted custom tag is authoritative for the normal geometry.
    local native_max=(w.fullscreen or 0)==1
    local was_fake=is_fake(w) or native_max
    if was_fake and not toggle and not native_max then return end
    if not was_fake or (native_max and not v5_box(w) and not normal_boxes[w.address]) then
        local px,py,pw,ph=w.at.x,w.at.y,w.size.x,w.size.y
        if native_max then
            -- The Lua window binding may not expose this optional method.
            local ok,box=pcall(function() return w:get_floating_restore_box() end)
            if ok and box then px,py,pw,ph=box.x,box.y,box.w,box.h
            elseif r then px,py,pw,ph=x+r.x,y+r.y,r.w,r.h
            else px,py,pw,ph=x+ww*.125,y+hh*.125,ww*.75,hh*.75 end
        end
        normal_boxes[w.address]={m=w.monitor.name,x=px-x,y=py-y,w=pw,h=ph}
    end
    local b=v5_box(w) or normal_boxes[w.address]
    if not b or b.m~=w.monitor.name then b=r end
    if not b then b={x=ww*.125,y=hh*.125,w=ww*.75,h=hh*.75} end
    local bw=math.floor(math.max(300,math.min(ww,b.w)))
    local bh=math.floor(math.max(200,math.min(hh,b.h)))
    local bx=math.floor(math.max(0,math.min(ww-bw,b.x)))
    local by=math.floor(math.max(0,math.min(hh-bh,b.y)))
    pending[w.address]=true
    if not v5_pilot(w) or (w.fullscreen or 0)~=0 or (w.fullscreen_client or 0)~=0 then set_state(id,0) end
    if was_fake and toggle then
        if v5_pilot(w) then v5_untag(w) end
        set_box(id,x+bx,y+by,bw,bh)
        normal_boxes[w.address]=nil
    else
        local mx,my,mw,mh=v5_max_box(w)
        set_box(id,mx,my,mw,mh)
        if v5_pilot(w) then v5_tag(w,bx,by,bw,bh) else set_state(id,1) end
    end
    if c then
        records[record_key(c,w.monitor.name)]={c=c,m=w.monitor.name,x=bx,y=by,w=bw,h=bh,fs=(was_fake and toggle) and 0 or 1}
        save_records()
    end
    pending[w.address]=nil
end
-- Called by the existing helper, only with a validated window address.
function windows_desktop_v4_max(a,toggle)
    local w=hl.get_window("address:"..a)
    fake_max(w,toggle)
end

local function remember(w)
    local c=key(w)
    if not c or pending[w.address] or not w.monitor or not w.at or not w.size then return end
    local fs=w.fullscreen or 0
    if (w.fullscreen_client or 0)>=2 then return end
    if is_fake(w) then fs=1 end
    if fs ~= 0 and fs ~= 1 then return end -- não salvar tela cheia de vídeo/jogo
    local x,y,ww,hh=area(w.monitor)
    if not x or ww<300 or hh<200 then return end
    local k=record_key(c,w.monitor.name)
    local old=records[k]
    local px,py,pw,ph=w.at.x,w.at.y,w.size.x,w.size.y
    if fs==1 then
        local b=v5_box(w) or normal_boxes[w.address]
        local ok,box=pcall(function() return w:get_floating_restore_box() end)
        if is_fake(w) and b and b.m==w.monitor.name then px,py,pw,ph=x+b.x,y+b.y,b.w,b.h
        elseif not is_fake(w) and ok and box and box.w>=300 and box.h>=200 then px,py,pw,ph=box.x,box.y,box.w,box.h
        elseif old and old.m==w.monitor.name then px,py,pw,ph=x+old.x,y+old.y,old.w,old.h
        else pw,ph=ww*.75,hh*.75; px,py=x+(ww-pw)/2,y+(hh-ph)/2 end
    end
    if not px or not py or not pw or not ph or pw<300 or ph<200 then return end
    pw=math.floor(math.min(ww,pw)); ph=math.floor(math.min(hh,ph))
    px=math.floor(math.max(0,math.min(ww-pw,px-x))); py=math.floor(math.max(0,math.min(hh-ph,py-y)))
    local r={c=c,m=w.monitor.name,x=px,y=py,w=pw,h=ph,fs=fs}
    if old and old.m==r.m and old.x==r.x and old.y==r.y and old.w==r.w and old.h==r.h and old.fs==r.fs then return end
    records[k]=r; save_records()
end
local function restore(w)
    local c=key(w); if not c then return end
    if not w.monitor then return end
    local r=records[record_key(c,w.monitor.name)]; if not r then return end
    if not w.size or w.size.x<300 or w.size.y<200 then return end
    local id="address:"..w.address
    local target=w.monitor
    if not target then return end
    local x,y,ww,hh=area(target); if not x or ww<300 or hh<200 then return end
    local width=math.floor(math.max(300,math.min(ww,r.w)))
    local height=math.floor(math.max(200,math.min(hh,r.h)))
    local px=math.floor(x+math.max(0,math.min(ww-width,r.x)))
    local py=math.floor(y+math.max(0,math.min(hh-height,r.y)))
    if (w.fullscreen or 0)>=2 or (w.fullscreen_client or 0)>=2 then return end
    if w.fullscreen==1 or is_fake(w) then
        hl.dispatch(hl.dsp.window.fullscreen_state({window=id,internal=0,client=0,action="set",layout_aware=false}))
    end
    -- A geometria flutuante é guardada, não aplicada, ao abrir em Preencher.
    if r.fs==1 then
        normal_boxes[w.address]={m=target.name,x=px-x,y=py-y,w=width,h=height}
        local mx,my,mw,mh=v5_max_box(w)
        set_box(id,mx,my,mw,mh)
        if v5_pilot(w) then v5_tag(w,px-x,py-y,width,height) else set_state(id,1) end
    else
        set_box(id,px,py,width,height)
    end
end
load_records()
-- Mantém o último estado em eventos de fechamento, troca de foco e maximização.
local previous=nil
hl.on("window.active",function(w)
    if previous and previous~=(w and w.address) then
        local p=hl.get_window("address:"..previous); if p then remember(p) end
    end
    previous=w and w.address or nil
end)
hl.on("window.close",function(w) remember(w); pending[w.address]=nil; normal_boxes[w.address]=nil end)
-- BEGIN ABERTURA IMEDIATA V5
-- window.open: janela inicializada, regras de janela aplicadas.
hl.on("window.open",function(w)
    local a=w.address
    local c=key(w)
    if not c or not w.monitor or not records[record_key(c,w.monitor.name)] then return end
    pending[a]=true
    local ok,err=pcall(restore,w)
    pending[a]=nil
    if not ok then error(err) end
end)
-- END ABERTURA IMEDIATA V5
hl.on("config.unload",function()
    local w=hl.get_active_window(); if w then remember(w) end
end)
-- Minimização pedida pela própria aplicação: encaminha a janela exata ao helper.
hl.on("window.minimize",function(w,minimize)
    if not w or not w.address or not w.address:match("^0x[0-9a-fA-F]+$") then return end
    if minimize then hl.exec_cmd(helper.." minimizar "..w.address)
    else hl.exec_cmd(helper.." restaurar-alvo "..w.address) end
end)
-- END WINDOWS-DESKTOP GEOMETRY V2
