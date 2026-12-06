# Controle de janelas para Hyprland

Esta base reúne o código da configuração testada com Hyprland 0.57.2 no Arch Linux.
O menu Quickshell organiza janelas, salva e restaura layouts. O splash aparece no
início da sessão. O snap pelas bordas e o redimensionamento em grupo ficam nos
plugins. O Hyprtab alterna janelas e recupera as que foram minimizadas.

| Pasta | Conteúdo |
| --- | --- |
| `menu/` | Menu e splash, motor de layouts e instalador |
| `plugins/` | Fontes do Edge Snap, CSD State Bridge, Resize Sync, Hyprtab e barras Omarchy |
| `configuracao/` | Regras locais de janelas e scripts de integração |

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

## Antes do primeiro commit

Revise os arquivos em `configuracao/`. São cópias de trabalho e podem conter
caminhos absolutos ou referências a componentes locais. A configuração raiz,
o tema, os presets, os registros de sessão e os binários ficam na instalação
ou nos backups. O instalador do menu cobre apenas o menu, o splash e o
carregamento da compilação local do Resize Sync. Uma instalação completa em
outra máquina ainda exige configurar o carregamento dos outros plugins e
integrar as regras Lua.
