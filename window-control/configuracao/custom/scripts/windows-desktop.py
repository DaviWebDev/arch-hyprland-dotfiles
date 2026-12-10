#!/usr/bin/env python3
"""Hyprland 0.57.x + illogical-impulse/end4-pC: perfil de janelas reversível.
Documentação: https://wiki.hypr.land/0.57.0/configuring/core/
Plugin opcional: https://github.com/hyprwm/hyprland-plugins/tree/main/hyprbars
Uso: plano | aplicar | status | barras | sem-barras | voltar | restaurar
Não executa pacman/sudo, não altera KDE, PAM, drivers ou Quickshell.
"""
from __future__ import annotations
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime

HOME = Path.home()

def xdg_home(name, default):
    path = Path(os.environ.get(name, ""))
    return path if path.is_absolute() else HOME / default

CFG = xdg_home('XDG_CONFIG_HOME', '.config') / 'hypr'
ENTRY = CFG / 'hyprland.lua'
RULES = CFG / 'hyprland/rules.lua'
CUSTOM = CFG / 'custom'
MODULE = CUSTOM / 'windows-desktop.lua'
BARS = CUSTOM / 'windows-desktop-bars.lua'
HELPER = CUSTOM / 'scripts/windows-desktop.py'
STATE = xdg_home('XDG_DATA_HOME', '.local/share') / 'hyprland-rebuild/windows-desktop'
SPECIAL = 'special:desktop-minimized'
MARK = '-- BEGIN WINDOWS-DESKTOP (configurar-janelas.py)'
END = '-- END WINDOWS-DESKTOP (configurar-janelas.py)'
SUPPRESS = re.compile(r'^([ \t]*)hl\.window_rule\(\{\s*match\s*=\s*\{\s*class\s*=\s*"\.\*"\s*\}\s*,\s*suppress_event\s*=\s*"maximize"\s*\}\s*\)\s*;?\s*$', re.M)
REPO = 'https://github.com/hyprwm/hyprland-plugins'
KEYS = [
 ('SUPER + Left',64,'left','encaixar-esquerda','Encaixar à esquerda'),
 ('SUPER + Right',64,'right','encaixar-direita','Encaixar à direita'),
 ('SUPER + Up',64,'up','maximizar','Maximizar'),
 ('SUPER + Down',64,'down','reduzir','Restaurar ou minimizar'),
 ('SUPER + SHIFT + Down',65,'down','restaurar','Restaurar minimizada'),
 ('SUPER + SHIFT + Left',65,'left','monitor-esquerda','Mover ao monitor esquerdo'),
 ('SUPER + SHIFT + Right',65,'right','monitor-direita','Mover ao monitor direito'),
 ('SUPER + D',64,'d','desktop','Mostrar/restaurar área de trabalho'),
 ('ALT + F4',8,'f4','fechar','Fechar janela'),
]

class Failure(RuntimeError): pass

def run(*args, timeout=20, check=True):
    p = subprocess.run([str(a) for a in args], text=True, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=timeout)
    s = p.stdout.strip()
    if check and p.returncode:
        raise Failure(f'{shlex.join(map(str,args))}: código {p.returncode}\n{s}')
    return s

def ctl(*args): return run('hyprctl', *args)
def data(cmd):
    try: return json.loads(ctl('-j', cmd))
    except (ValueError, TypeError) as e: raise Failure(f'JSON inválido de hyprctl {cmd}') from e

def dispatch(code):
    s = ctl('dispatch', 'hl.dsp.' + code)
    if s.strip().lower() != 'ok': raise Failure(f'Dispatch falhou: {code}\n{s}')

def lua_str(s):
    # Lua string literal; no shell interpolation.
    return '"' + str(s).replace('\\','\\\\').replace('"','\\"').replace('\n','\\n').replace('\r','\\r') + '"'

def address(w):
    a = w.get('address','')
    if not re.fullmatch(r'0x[0-9a-fA-F]+', a) or int(a,16)==0: raise Failure('Nenhuma janela válida em foco.')
    return a

def selector(w): return lua_str('address:' + address(w))
def active():
    w = data('activewindow')
    if not isinstance(w,dict) or not w: raise Failure('Nenhuma janela em foco.')
    address(w); return w

def atomic(p, content, mode=0o600):
    if p.is_symlink() or (p.exists() and not p.is_file()): raise Failure(f'Arquivo não regular: {p}')
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists(): mode = p.stat().st_mode & 0o777
    fd, name = tempfile.mkstemp(prefix='.windows-desktop-',dir=p.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(content); f.flush(); os.fsync(f.fileno())
        os.chmod(name,mode); os.replace(name,p)
    finally:
        if os.path.exists(name): os.unlink(name)

def write(p, s): atomic(p,s.encode('utf-8'))
def read(p):
    if p.is_symlink() or not p.is_file(): raise Failure(f'Arquivo regular esperado: {p}')
    return p.read_text(encoding='utf-8')
def digest(p):
    if p.is_symlink(): raise Failure(f'Symlink não aceito: {p}')
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None

def confirm(msg):
    if input(msg + ' [digite SIM]: ').strip() != 'SIM': raise Failure('Cancelado pelo usuário.')

def config_ok():
    s=ctl('configerrors')
    if s and s.lower() not in ('ok','no errors','no config errors','no errors found','[]'):
        raise Failure('Erros de configuração do Hyprland:\n'+s)

def reload_check():
    s=ctl('reload')
    if s.lower()!='ok': raise Failure('Reload: '+s)
    time.sleep(0.8); config_ok()

def online():
    if not os.environ.get('HYPRLAND_INSTANCE_SIGNATURE'): return False
    try: return bool(data('version'))
    except Exception: return False

def preflight():
    if os.geteuid()==0: raise Failure('Não execute com sudo/root.')
    if not online(): raise Failure('Execute dentro do Hyprland (não KDE).')
    v=data('version')
    ver=str(v.get('version','')) if isinstance(v,dict) else str(v)
    if not re.search(r'(?<!\d)0\.57\.\d+',ver): raise Failure(f'Versão fora da série 0.57.x: {ver}')
    for p in (CFG,CUSTOM,CUSTOM/'scripts'):
        if p.is_symlink(): raise Failure(f'Diretório symlink não suportado: {p}')
    config_ok(); print('Hyprland:',ver,'| configuração atual sem erros reportados')

def binding_list():
    rows=data('binds')
    if not isinstance(rows,list) or any(not isinstance(r,dict) or 'modmask' not in r or 'key' not in r for r in rows):
        raise Failure('Formato de atalhos inesperado. Nada alterado.')
    return rows

def matches(rows,mask,key):
    return [r for r in rows if r.get('modmask')==mask and str(r.get('key','')).lower()==key and r.get('submap','') in ('','reset',None)]

def key_specs(rows):
    specs=list(KEYS)
    if not matches(rows,8,'tab'):
        specs.append(('ALT + Tab',8,'tab','alternar','Alternar janelas'))
    else: print('Alt+Tab: atalho existente será preservado.')
    return specs

def cmd(action): return shlex.join([sys.executable,str(HELPER),'acao',action])

def unbind_variants(key, existing):
    parts=key.split(' + '); mods=parts[:-1]; sym=parts[-1]
    import itertools
    return sorted({' + '.join([*p,k]) for p in itertools.permutations(mods)
                   for k in {sym,sym.upper(),sym.lower(),sym.title(),*[str(r['key']) for r in existing]}})

def make_module(rows):
    specs=key_specs(rows)
    lines=['-- Gerado por configurar-janelas.py; carregado depois dos shellOverrides.',
           'hl.config({',
           '    general = { resize_on_border = true, border_size = 2,',
           '        snap = { enabled = true, monitor_gap = 12, window_gap = 12, respect_gaps = false } },',
           '    input = { follow_mouse = 0, float_switch_override_focus = 0, focus_on_close = 2 },',
           '    misc = { float_force_onscreen = 1, new_float_force_onscreen = 2, enable_swallow = false },',
           '})',
           '-- Novas janelas normais flutuam; menus layer-shell não são janelas normais.',
           'hl.window_rule({ name = "desktop-float", match = { class = ".+" }, float = true })',
           'hl.window_rule({ name = "desktop-remember-size", match = { float = true }, persistent_size = true })',
           '-- Preserva as regras originais de diálogos, PiP e as cores/animações.',
           '']
    for key,mask,sym,action,description in specs:
        existing=matches(rows,mask,sym)
        if existing:
            print(f'Atalho {key}: substituirá {len(existing)} definição(ões) existente(s).')
            for r in existing: print('  ',r.get('description') or r.get('dispatcher'),str(r.get('arg',''))[:120])
        # Unbind case-sensitive: try canonical keysym and existing spelling.
        lines += [f'hl.unbind({lua_str(k)})' for k in unbind_variants(key,existing)]
        lines.append(f'hl.bind({lua_str(key)}, hl.dsp.exec_cmd({lua_str(cmd(action))}), {{ description = {lua_str("Desktop: "+description)} }})')
    # Optional file only exists after explicit titlebar phase.
    lines += ['',f'local f = io.open({lua_str(BARS)}, "r")',
              f'if f then f:close(); dofile({lua_str(BARS)}) end','']
    return '\n'.join(lines), specs

def plan():
    if not ENTRY.is_file() or not RULES.is_file(): raise Failure('Estrutura II não encontrada em ~/.config/hypr.')
    entry=read(ENTRY); rules=read(RULES)
    if MARK in entry or MODULE.exists() or HELPER.exists() or BARS.exists(): raise Failure('Perfil já existente ou resíduo encontrado. Use status/voltar.')
    if not re.search(r'require\s*\(\s*[\"\']hyprland\.shellOverrides\.main[\"\']\s*\)',entry):
        raise Failure('Ordem de carregamento diferente da esperada; não alterada.')
    # Only remove the precise stock global suppression, no broad replacements.
    newrules,n=SUPPRESS.subn(lambda m:m.group(1)+'-- WINDOWS-DESKTOP: supressão global de maximizar desativada.',rules)
    if n>1 or (n==0 and re.search(r'(?m)^[^\n-]*suppress_event\s*=\s*["\'][^"\'\n]*maximize',rules)):
        raise Failure('Regra de maximização diferente da esperada; revisão manual necessária.')
    rows=binding_list(); module,specs=make_module(rows)
    hook=entry.rstrip()+'\n\n'+MARK+'\n'+f'dofile({lua_str(MODULE)})\n'+END+'\n'
    files={ENTRY:hook.encode(),MODULE:module.encode(),HELPER:Path(__file__).read_bytes()}
    if n: files[RULES]=newrules.encode()
    print('\nArquivos a modificar/criar:')
    for p in files: print(' ',p)
    print('Regra global de bloqueio de maximização:', 'será desativada' if n else 'não encontrada')
    print('Novas janelas flutuantes, foco por clique, bordas redimensionáveis, snap e atalhos.')
    print('KWallet, Vibrance, ABNT2, monitores, tema e KDE não serão reconfigurados.')
    return files,specs

def manifest_path(stage): return STATE / (stage+'.json')
def create_tx(stage,files,extra=None):
    m=manifest_path(stage)
    if m.exists(): raise Failure(f'Transação {stage} já existe. Use status/voltar.')
    backup=STATE/'backups'/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+stage)
    backup.mkdir(parents=True,mode=0o700)
    records=[]
    for i,(p,content) in enumerate(files.items()):
        old=digest(p); rec={'path':str(p),'before':old,'after':hashlib.sha256(content).hexdigest(),'mode':None,'backup':None}
        if old is not None:
            dest=backup/f'{i}-{p.name}'; shutil.copy2(p,dest); rec.update(backup=str(dest),mode=p.stat().st_mode&0o777)
        records.append(rec)
    info={'stage':stage,'backup_dir':str(backup),'records':records,'extra':extra or {}}
    write(m,json.dumps(info,indent=2,ensure_ascii=False)+'\n')
    print('Backup:',backup)
    return info

def load_tx(stage): return json.loads(read(manifest_path(stage)))
def restore_tx(stage):
    info=load_tx(stage); allowed={str(p) for p in (ENTRY,RULES,MODULE,HELPER,BARS)}
    for r in info['records']:
        p=Path(r['path']); cur=digest(p)
        if str(p) not in allowed or cur not in (r['before'],r['after']):
            raise Failure(f'Arquivo alterado depois da instalação: {p}. Não será sobrescrito. Backup: {info["backup_dir"]}')
        if r['before'] is not None and digest(Path(r['backup']))!=r['before']: raise Failure('Backup não confere: '+r['path'])
    # Remove entry hook first when restoring; no original data overwritten silently.
    for r in info['records']:
        p=Path(r['path'])
        if digest(p)==r['before']: continue
        if r['before'] is None: p.unlink()
        else: atomic(p,Path(r['backup']).read_bytes(),r['mode'])
    manifest_path(stage).unlink()
    print('Configuração restaurada:',stage,'| backup mantido em',info['backup_dir'])
    return info

def verify_binds(specs):
    rows=binding_list()
    for key,mask,sym,*_ in specs:
        r=matches(rows,mask,sym)
        if len(r)!=1 or not ('Desktop:' in str(r[0].get('description','')) or 'windows-desktop.py' in str(r[0].get('arg',''))):
            raise Failure(f'Atalho não exclusivo ou não confirmado: {key} ({len(r)} entradas).')

def apply():
    preflight(); files,specs=plan(); confirm('Aplicar perfil de janelas?')
    create_tx('base',files)
    try:
        # Load hook last: prevents watcher from observing a missing module.
        for p in sorted(files,key=lambda p:p==ENTRY): atomic(p,files[p])
        reload_check(); verify_binds(specs)
        print('Configuração aplicada e atalhos conferidos. Teste NOVAS janelas; as já abertas mantêm seu estado.')
    except (Exception,KeyboardInterrupt):
        print('Falha; restaurando configurações anteriores.',file=sys.stderr)
        restore_tx('base'); reload_check(); raise

# Operações de janelas: dados do IPC, sem depender de coordenadas fixas.
def runtime_dir():
    raw=os.environ.get('XDG_RUNTIME_DIR'); sig=os.environ.get('HYPRLAND_INSTANCE_SIGNATURE','')
    if not raw or not re.fullmatch(r'[A-Za-z0-9_.-]+',sig) or sig in ('.','..'): raise Failure('Sessão Hyprland não identificada.')
    p=Path(raw)/('windows-desktop-'+sig); p.mkdir(mode=0o700,exist_ok=True)
    if p.is_symlink() or p.stat().st_uid!=os.getuid(): raise Failure('Diretório de runtime inválido.')
    return p

def read_runtime(p):
    if not p.exists(): return {'hidden':[],'desktop':{}}
    return json.loads(read(p))
def save_runtime(p,s): write(p,json.dumps(s,ensure_ascii=False))
def winlist(): return data('clients')
def get_window(a): return next((w for w in winlist() if w.get('address')==a),None)
def workspace(w): return w.get('workspace',{}).get('name','')
def ws_selector(w):
    ws=w.get('workspace',{}); name=ws.get('name',''); ident=ws.get('id')
    if isinstance(ident,int) and ident>0: return str(ident)
    if name and not name.startswith('special:'): return 'name:'+name
    raise Failure('Ação indisponível em workspace especial.')
# DESKTOP-V5 PILOTO ESTADO
# A tag identifica Preencher mesmo quando o compositor e o cliente estão 0/0.
def v5_is_max(w):
    return any(re.fullmatch(r'desktop-v5-max_-?\d+_-?\d+_\d+_\d+',t) for t in w.get('tags',[]) if isinstance(t,str))
def fullscreen(w):
    internal=int(w.get('fullscreen',0))
    client=int(w.get('fullscreenClient',0))
    if internal>=2 or client>=2: return internal if internal>=2 else client
    if v5_is_max(w): return internal or 1
    return internal or (1 if client==1 else 0)
def fake_max(w,toggle=False):
    code='windows_desktop_v4_max('+lua_str(address(w))+','+str(toggle).lower()+')'
    if ctl('eval',code).lower()!='ok': raise Failure('Falha no comando de maximização independente.')
def unfullscreen(w):
    if w.get('fullscreen',0)==0 and (w.get('fullscreenClient')==1 or (w.get('fullscreenClient',0)==0 and v5_is_max(w))):
        fake_max(w,True); return
    if fullscreen(w): dispatch(f'window.fullscreen_state({{window={selector(w)}, internal=0, client=0, action="set", layout_aware=false}})')
def float_window(w):
    if not w.get('floating'): dispatch(f'window.float({{window={selector(w)}, action="enable"}})')
def move_ws(w,target,follow=False):
    dispatch(f'window.move({{window={selector(w)}, workspace={lua_str(target)}, follow={str(follow).lower()}}})')
def maximize(w,toggle=False):
    if int(w.get('fullscreen',0))>=2 or int(w.get('fullscreenClient',0))>=2: return
    float_window(w)
    fake_max(w,toggle)

def workarea(m, titlebars=False):
    scale=float(m.get('scale',1)); width=float(m['width']); height=float(m['height'])
    if int(m.get('transform',0)) in (1,3,5,7): width,height=height,width
    left,top,right,bottom=map(int,m.get('reserved',[0,0,0,0]))
    # Keep space for border and optional server-side titlebar.
    pad=6; head=34 if titlebars else pad
    x=int(m['x'])+left+pad; y=int(m['y'])+top+head
    ww=int(width/scale)-left-right-2*pad; hh=int(height/scale)-top-bottom-head-pad
    if ww<200 or hh<200: raise Failure('Área útil do monitor insuficiente.')
    return x,y,ww,hh

def v5_reserved_height(w):
    # O IPC eval devolve ok ou erro, não o valor Lua. Consultar os dois
    # valores válidos do plugin; nil/resultado ambíguo não vira zero.
    height = re.search(r'^int:\s*(\d+)\s*$', ctl('getoption','plugin:hyprbars:bar_height'), re.M)
    if not height: raise Failure('Altura Omarchy indisponível; encaixe cancelado.')
    expected = int(height.group(1))
    call = 'hl.plugin.hyprbars.reserved_height(' + lua_str(address(w)) + ')'
    found = []
    for value in dict.fromkeys((0, expected)):
        p = subprocess.run(['hyprctl','eval','assert('+call+'=='+str(value)+', "reserva diferente")'],
                           capture_output=True,text=True,timeout=10)
        if p.returncode == 0 and p.stdout.strip().lower() == 'ok': found.append(value)
    if len(found) != 1: raise Failure('Reserva individual indisponível ou ambígua; encaixe cancelado sem mover a janela.')
    return found[0]


def snap(w,side):
    if workspace(w).startswith('special:'): raise Failure('Restaure a janela antes de encaixar.')
    mon=next((m for m in data('monitors') if m['id']==w['monitor']),None)
    if mon is None: raise Failure('Monitor não identificado.')
    # V5: consultar a decoração real antes de alterar a janela.
    bar = v5_reserved_height(w)
    scale=float(mon.get('scale',1)); width=float(mon['width']); height=float(mon['height'])
    if int(mon.get('transform',0)) in (1,3,5,7): width,height=height,width
    left,top,right,bottom=map(int,mon.get('reserved',[0,0,0,0]))
    available_w=int(width/scale)-left-right
    available_h=int(height/scale)-top-bottom
    outer_w=available_w//2
    outer_x=int(mon['x'])+left
    if side=='right': outer_x+=outer_w; outer_w=available_w-outer_w
    x=outer_x+2; y=int(mon['y'])+top+2+bar
    half=outer_w-4; hh=available_h-4-bar
    if half<200 or hh<200: raise Failure('Área útil do monitor insuficiente.')
    unfullscreen(w); float_window(w)
    dispatch(f'window.resize({{window={selector(w)}, x={half}, y={hh}, relative=false}})')
    dispatch(f'window.move({{window={selector(w)}, x={x}, y={y}, relative=false}})')

def hide(w,s,p,group=None):
    if workspace(w).startswith('special:') or w.get('pinned'): return
    rec={'address':address(w),'workspace':ws_selector(w),'fullscreen':fullscreen(w),'group':group}
    # Persist before moving, so a failed dispatch never loses the restoration target.
    s['hidden']=[r for r in s['hidden'] if r['address']!=rec['address']]+[rec]; save_runtime(p,s)
    try: unfullscreen(w); move_ws(w,SPECIAL)
    except Exception:
        # Keep record if it actually reached the hidden workspace.
        current=get_window(rec['address'])
        if not current or workspace(current)!=SPECIAL:
            s['hidden'].remove(rec); save_runtime(p,s)
        raise

def restore_record(rec,s,p,focus=False):
    w=get_window(rec['address'])
    if w and workspace(w)==SPECIAL:
        move_ws(w,rec['workspace'],follow=focus)
        if rec.get('fullscreen')==1:
            current=get_window(rec['address'])
            if current: maximize(current)
        elif rec.get('fullscreen') in (2,3):
            dispatch(f'window.fullscreen({{window={selector(w)}, mode="fullscreen", action="set", layout_aware=false}})')
        if focus: dispatch(f'focus({{window={selector(w)}}})')
    s['hidden'].remove(rec); save_runtime(p,s)

def restore_last(s,p):
    while s['hidden']:
        rec=s['hidden'][-1]; w=get_window(rec['address']); restore_record(rec,s,p,True)
        if w and workspace(w)==SPECIAL: return

def restore_all():
    if not online(): return
    rd=runtime_dir(); p=rd/'state.json'
    with (rd/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX); s=read_runtime(p)
        for rec in s['hidden'][:]: restore_record(rec,s,p)
        remaining=[w for w in winlist() if workspace(w)==SPECIAL]
        if remaining:
            # Failsafe for state loss: leave no windows hidden on uninstall.
            ws=data('activeworkspace'); target=str(ws.get('id'))
            if not target.isdigit() or int(target)<=0: raise Failure('Abra um workspace normal para restaurar janelas.')
            for w in remaining: move_ws(w,target)
        s['desktop']={}; save_runtime(p,s)

def alternate_visible():
    # Stable cycle across active normal workspaces of all monitors.
    monitors=data('monitors')
    visible={m.get('activeWorkspace',{}).get('id') for m in monitors if not m.get('disabled',False)}
    visible={i for i in visible if isinstance(i,int) and i>0}
    windows=[w for w in winlist() if w.get('workspace',{}).get('id') in visible
             and w.get('mapped',True) and not w.get('hidden',False) and w.get('acceptsInput',True)
             and re.fullmatch(r'0x[0-9a-fA-F]+',str(w.get('address',''))) and w.get('address')!='0x0']
    windows.sort(key=lambda w: (str(w.get('stableId') or w['address']),w['address']))
    if not windows: return
    current=data('activewindow').get('address')
    index=next((i for i,w in enumerate(windows) if w['address']==current),-1)
    target=windows[(index+1)%len(windows)]
    if target['address']==current: return
    dispatch(f'focus({{window={selector(target)}}})')
    dispatch(f'window.alter_zorder({{window={selector(target)}, mode="top"}})')

def action(name, target=None):
    if not online(): raise Failure('Sem sessão Hyprland ativa.')
    rd=runtime_dir(); p=rd/'state.json'
    with (rd/'lock').open('a') as f:
        fcntl.flock(f,fcntl.LOCK_EX); s=read_runtime(p)
        if name=='restaurar': restore_last(s,p); return
        if name=='desktop':
            ws=data('activeworkspace'); ident=str(ws.get('id'))
            if not ident.isdigit() or int(ident)<=0: return
            group='desktop:'+ident
            existing=[r for r in s['hidden'] if r.get('group')==group]
            if existing:
                for r in existing[:]: restore_record(r,s,p)
            else:
                for w in winlist():
                    if w.get('workspace',{}).get('id')==int(ident) and w.get('mapped',True) and not w.get('hidden',False): hide(w,s,p,group)
            return
        if name=='alternar': alternate_visible(); return
        if name=='restaurar-alvo':
            rec=next((r for r in s['hidden'] if r['address']==target),None)
            if rec: restore_record(rec,s,p,True)
            return
        w=get_window(target) if target else active()
        if not w: return
        if name=='fechar': dispatch(f'window.close({{window={selector(w)}}})')
        elif name=='maximizar': maximize(w)
        elif name=='alternar-max': maximize(w,toggle=True)
        elif name=='reduzir':
            if fullscreen(w): unfullscreen(w)
            else: hide(w,s,p)
        elif name=='minimizar': hide(w,s,p)
        elif name.startswith('encaixar-'): snap(w,'left' if name.endswith('esquerda') else 'right')
        elif name.startswith('monitor-'):
            mons=data('monitors'); current=next((m for m in mons if m['id']==w['monitor']),None)
            if current is None: raise Failure('Monitor atual não encontrado.')
            left=name.endswith('esquerda')
            candidates=[m for m in mons if (m['x']<current['x'] if left else m['x']>current['x']) and not m.get('disabled',False)]
            if not candidates: return
            target=min(candidates,key=lambda m:abs(m['x']-current['x']))['name']
            was_max=fullscreen(w)==1
            if was_max: unfullscreen(w)
            dispatch(f'window.move({{window={selector(w)}, monitor={lua_str(target)}, follow=true}})')
            if was_max:
                current=get_window(address(w))
                if current: maximize(current)
        else: raise Failure('Ação desconhecida.')

def plugin_loaded(): return bool(re.search(r'\bhyprbars\b',ctl('plugin','list'),re.I))

def plugin_run(*args):
    print('$ hyprpm',*args,flush=True)
    p=subprocess.run(['hyprpm',*args],timeout=1800)
    if p.returncode: raise Failure(f'hyprpm {args}: código {p.returncode}')

def bars_lua():
    # Exclude applications with their own titlebars; class regex is adjustable.
    exclusions='^(brave-browser|Brave-browser|brave|Brave|chromium|Chromium|google-chrome|Google-chrome|firefox|Firefox|code|Code|code-oss|VSCodium|codium|discord|Discord|vesktop|Vesktop|org.gnome..*|org.gtk..*|quickshell|Quickshell|steam|Steam|steam_app_.*)$'
    def btn(bg,fg,icon,a):
        return f'    hl.plugin.hyprbars.add_button({{ bg_color = "rgb({bg})", fg_color = "rgb({fg})", size = 18, icon = {lua_str(icon)}, action = {lua_str(cmd(a))} }})'
    return '\n'.join(['-- Hyprbars opcional; apenas se API do plugin estiver carregada.',
        'hl.on("hyprland.start", function() hl.exec_cmd("hyprpm reload") end)',
        'if hl.plugin and hl.plugin.hyprbars and hl.plugin.hyprbars.add_button then',
        '    hl.config({ plugin = { hyprbars = { bar_height = 30, bar_text_size = 12, bar_padding = 8, bar_button_padding = 6, on_double_click = '+lua_str(cmd('alternar-max'))+' } } })',
        '    hl.window_rule({ name = "desktop-no-duplicate-bar", match = { class = '+lua_str(exclusions)+' }, ["hyprbars:no_bar"] = true })',
        '    hl.window_rule({ name = "desktop-no-pip-bar", match = { title = "^([Pp]icture[- ]?[Ii]n[- ]?[Pp]icture).*$" }, ["hyprbars:no_bar"] = true })',
        btn('d64b4b','ffffff','X','fechar'),btn('565b65','ffffff','□','alternar-max'),btn('565b65','ffffff','–','minimizar'),
        'end',''])

def bars():
    preflight()
    if not manifest_path('base').exists(): raise Failure('Aplique primeiro o perfil base.')
    if manifest_path('barras').exists() or BARS.exists(): raise Failure('Configuração de barras já existe.')
    if not shutil.which('hyprpm'): raise Failure('hyprpm não encontrado; não instalaremos pacotes automaticamente.')
    print('Hyprbars é um plugin C++ dependente da ABI do Hyprland. Pode falhar ao compilar ou causar crash.')
    print('Não será instalado HyprMod nem alterado o Quickshell. Se falhar, mantenha o perfil nativo.')
    old=plugin_loaded(); listing=run('hyprpm','list'); print(listing)
    # Refuse an already enabled-but-unloaded plugin: do not change someone else’s plugin state blindly.
    if not old and re.search(r'hyprbars[^\n]*(?:\n[^\n]*?){0,2}enabled\s*:\s*(true|yes)',listing,re.I):
        raise Failure('Hyprbars já habilitado mas não carregado; revisar hyprpm antes.')
    confirm('Habilitar barras opcionais via hyprpm?')
    files={BARS:bars_lua().encode()}; create_tx('barras',files,{'plugin_was_loaded':old})
    try:
        if not old:
            if not re.search(r'\bhyprbars\b',listing,re.I): plugin_run('add',REPO)
            plugin_run('enable','hyprbars'); plugin_run('reload')
        if not plugin_loaded(): raise Failure('Plugin não está carregado, mesmo após hyprpm reload.')
        atomic(BARS,files[BARS]); reload_check()
        if not plugin_loaded(): raise Failure('Plugin desapareceu após reload.')
        print('Hyprbars carregado. Teste Dolphin/terminal e aplicativos com barra própria.')
    except (Exception,KeyboardInterrupt):
        print('Falha na fase de barras; removendo apenas esta configuração.',file=sys.stderr)
        restore_tx('barras')
        if not old:
            try: plugin_run('disable','hyprbars')
            except Exception as e: print('Não foi possível desabilitar automaticamente:',e,file=sys.stderr)
        if online(): reload_check()
        raise

def remove_bars():
    if not manifest_path('barras').exists(): print('Nenhuma transação de barras.'); return
    info=restore_tx('barras')
    if not info.get('extra',{}).get('plugin_was_loaded'):
        try: plugin_run('disable','hyprbars')
        except Exception as e: print('Aviso: desabilite o plugin manualmente se necessário: hyprpm disable hyprbars\n',e,file=sys.stderr)
    if online(): reload_check()

def rollback():
    if online(): restore_all()
    if manifest_path('barras').exists(): remove_bars()
    if manifest_path('base').exists(): restore_tx('base')
    else: print('Nenhuma transação base.')
    if online(): reload_check()
    else: print('Fora do Hyprland; arquivos restaurados, serão lidos no próximo login.')

def status():
    for stage in ('base','barras'):
        p=manifest_path(stage); print(stage+':', 'instalado/pendente' if p.exists() else 'não instalado')
        if p.exists():
            info=load_tx(stage); print('  Backup:',info['backup_dir'])
            for r in info['records']:
                current=digest(Path(r['path'])); print('  ', 'OK' if current==r['after'] else 'DIFERENTE',r['path'])
    if online():
        print('Erros de configuração:',ctl('configerrors') or '(nenhum reportado)')
        print('Plugins:',ctl('plugin','list') or '(nenhum)')
    else: print('Sem sessão Hyprland ativa.')

def main():
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('modo',nargs='?',default='plano',choices=['plano','aplicar','status','barras','sem-barras','voltar','restaurar','acao'])
    parser.add_argument('acao',nargs='?')
    parser.add_argument('target',nargs='?')
    args=parser.parse_args()
    if os.geteuid()==0: raise Failure('Não execute com sudo/root.')
    if args.modo=='acao': action(args.acao,args.target); return
    if args.modo=='plano': preflight(); plan(); print('\nSimulação: nenhum arquivo modificado.'); return
    if args.modo=='status': status(); return
    if args.modo=='restaurar': restore_all(); return
    STATE.mkdir(parents=True,mode=0o700,exist_ok=True)
    if STATE.is_symlink(): raise Failure('Diretório de estado é um symlink.')
    with (STATE/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        {'aplicar':apply,'barras':bars,'sem-barras':remove_bars,'voltar':rollback}[args.modo]()

if __name__=='__main__':
    try: main()
    except (Failure,OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired,KeyboardInterrupt) as e:
        print(f'ERRO: {e}',file=sys.stderr); sys.exit(1)
