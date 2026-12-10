# Controle de janelas para Hyprland

Esta base reúne o código da configuração testada com Hyprland 0.57.2 no Arch Linux.
O menu Quickshell organiza janelas, salva e restaura layouts. O splash aparece no
início da sessão. O snap pelas bordas e o redimensionamento em grupo ficam nos
plugins. O Hyprtab alterna janelas e recupera as que foram minimizadas.

| Pasta | Conteúdo |
| --- | --- |
| `menu/` | Menu e splash, motor de layouts e instalador |
| `plugins/` | Fontes do Edge Snap, CSD State Bridge, Resize Sync, Hyprtab e barras Omarchy |
| `configuracao/` | Regras de janelas, atalhos e carregamento dos plugins |

## Verificar o motor

```bash
python3 menu/snap-layout-apply.py --testar
```

## Reinstalar o menu na máquina já configurada

Na sessão do Hyprland, execute `python3 menu/instalar-menu-hyprland.py`.
Para apontar para uma compilação local específica do Resize Sync, use
`--resize-sync /caminho/snap-layout-resize-sync.so`. O menu usa a API Lua do
Resize Sync para calcular limites e a API do plugin de barras para medir as
decorações. A compilação dos plugins precisa ser compatível com o Hyprland
instalado.

## Integração em outra instalação

As regras usam `XDG_CONFIG_HOME`, com padrão em `~/.config`. Os plugins e a
geometria ficam em `${XDG_DATA_HOME:-$HOME/.local/share}/hyprland-rebuild`.
O Edge Snap procura a paleta do Quickshell em
`${XDG_STATE_HOME:-$HOME/.local/state}/quickshell/user/generated/colors.json`.

1. Compile com os arquivos de desenvolvimento correspondentes à sua build do
   Hyprland. Use os Makefiles em `plugins/edge-snap`, `plugins/csd-state-bridge`,
   `plugins/snap-layout-resize-sync` e `plugins/hyprtab/plugins/hyprtab`, e o
   CMake em `plugins/omarchy-titlebars`.
2. Dentro de `hyprland-rebuild/plugins`, crie uma pasta por plugin. Copie cada
   `.so` para sua pasta com o nome indicado abaixo. Copie também o `runner.py`
   do Edge Snap e o `runner.py` e o `classes.json` da ponte CSD junto de suas
   respectivas bibliotecas. O diretório é gravável pelo usuário da sessão
   para que os auxiliares possam registrar ações. A configuração padrão da
   ponte CSD habilita a classe X11 `steam`.
3. Copie os arquivos de `configuracao/custom/` para o diretório `hypr/custom/`
   da configuração local. Crie `hyprland-rebuild/windows-desktop/` para a memória
   de geometria. Ao final do `hyprland.lua`, depois das regras do seu tema,
   carregue os módulos na ordem abaixo.
4. Com Edge Snap e CSD State Bridge carregados na sessão, rode
   `python3 configuracao/autoload/iniciar.py` para registrar o autoload. Em
   seguida, use o instalador do menu com `--resize-sync` apontando para a
   biblioteca compilada. Ele configura o splash e o autoload do Resize Sync.

| Biblioteca em `hyprland-rebuild/plugins/` | Arquivos adicionais na mesma pasta |
| --- | --- |
| `edge-snap/edge-snap.so` | `runner.py` |
| `csd-state-bridge/csd-state-bridge.so` | `runner.py`, `classes.json` |
| `snap-layout-resize-sync/snap-layout-resize-sync.so` | |
| `hyprtab/hyprtab.so` | |
| `omarchy-titlebars/titlebars.so` | |

```lua
local config_home = os.getenv("XDG_CONFIG_HOME")
if not config_home or config_home:sub(1, 1) ~= "/" then config_home = os.getenv("HOME") .. "/.config" end
dofile(config_home .. "/hypr/custom/windows-desktop.lua")
dofile(config_home .. "/hypr/custom/hyprtab-desktop.lua")
```

As regras aceitam um `windows-desktop-bars.lua` local opcional. O tema, os
presets, a memória de geometria e os backups pertencem à instalação. O helper
`windows-desktop.py` tem modos de administração do perfil antigo, enquanto os
módulos atuais usam a entrada `acao`.
