#!/usr/bin/env python3
"""Snap Layout Manager v0.5.5.1.6.4 — compatibilidade experimental com janelas Wayland normais.
Sem --aplicar: somente leitura. Não altera plugins nem configurações.
"""
from __future__ import annotations
import argparse
import os
import fcntl
import tempfile
import uuid
from pathlib import Path
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from fractions import Fraction as F
import json
import math
import subprocess
import sys
import unittest
import re
from unittest.mock import patch

VERSION = '0.5.5.1.6.4'
INSET = 2
MIN_CLIENT = 200
LAYOUTS = {
    'two-columns': ((0,0,F(1,2),1),(F(1,2),0,1,1)),
    'three-columns': ((0,0,F(1,3),1),(F(1,3),0,F(2,3),1),(F(2,3),0,1,1)),
    'main-plus-two': ((0,0,F(1,2),1),(F(1,2),0,1,F(1,2)),(F(1,2),F(1,2),1,1)),
    'grid-2x2': ((0,0,F(1,2),F(1,2)),(F(1,2),0,1,F(1,2)),(0,F(1,2),F(1,2),1),(F(1,2),F(1,2),1,1)),
}
NAMES = {'two-columns':'Duas colunas','three-columns':'Três colunas','main-plus-two':'Principal + duas','grid-2x2':'Grid 2 × 2'}

class InvalidGeometry(ValueError): pass

def integer(v, label):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or int(v)!=v:
        raise InvalidGeometry(f'{label}: inteiro inválido')
    return int(v)

def number(v, label):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):
        raise InvalidGeometry(f'{label}: número inválido')
    return float(v)

@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int
    def contains(self,x,y): return self.x<=x<self.x+self.w and self.y<=y<self.y+self.h
    def inset(self,n): return Rect(self.x+n,self.y+n,self.w-2*n,self.h-2*n)
    def content(self,bar):
        bar=integer(bar,'reserva da title bar')
        if bar<0 or self.w<MIN_CLIENT or self.h-bar<MIN_CLIENT:
            raise InvalidGeometry('área de conteúdo insuficiente')
        return Rect(self.x,self.y+bar,self.w,self.h-bar)

@dataclass(frozen=True)
class Monitor:
    name: str
    id: int
    logical: Rect
    usable: Rect
    workspace: int
    scale: float
    transform: int

    @classmethod
    def from_json(cls,m):
        if not isinstance(m,dict): raise InvalidGeometry('monitor inválido')
        if m.get('disabled') or m.get('mirrorOf') not in (None,'','none'): return None
        name=m.get('name')
        if not isinstance(name,str) or not name: raise InvalidGeometry('monitor sem nome')
        x,y=integer(m['x'],'x'),integer(m['y'],'y')
        w,h=integer(m['width'],'width'),integer(m['height'],'height')
        scale=number(m['scale'],'scale')
        if w<=0 or h<=0 or scale<=0: raise InvalidGeometry(f'{name}: tamanho/escala inválidos')
        transform=integer(m.get('transform',0),'transform')
        if transform not in range(8): raise InvalidGeometry(f'{name}: transformação inválida')
        if transform in (1,3,5,7): w,h=h,w
        # Same rounding as v0.5.4.3 runner.py / windows-desktop.py.
        w,h=int(w/scale),int(h/scale)
        reserved=m.get('reserved')
        if not isinstance(reserved,list) or len(reserved)!=4: raise InvalidGeometry(f'{name}: reserved inválido')
        left,top,right,bottom=(integer(v,'reserved') for v in reserved)
        if min(left,top,right,bottom)<0 or w-left-right<=0 or h-top-bottom<=0: raise InvalidGeometry(f'{name}: área útil inválida')
        ws=m.get('activeWorkspace')
        if not isinstance(ws,dict): raise InvalidGeometry(f'{name}: workspace ausente')
        return cls(name,integer(m['id'],'id'),Rect(x,y,w,h),Rect(x+left,y+top,w-left-right,h-top-bottom),integer(ws['id'],'workspace'),scale,transform)


def geometry(area,layout,bar=None):
    if layout not in LAYOUTS: raise InvalidGeometry('layout desconhecido')
    if area.w<=0 or area.h<=0: raise InvalidGeometry('área útil inválida')
    result=[]
    for x0,y0,x1,y1 in LAYOUTS[layout]:
        # Compute both boundaries from the same origin: odd widths have no lost pixels.
        x=math.floor(area.w*x0); y=math.floor(area.h*y0)
        endx=math.floor(area.w*x1); endy=math.floor(area.h*y1)
        outer=Rect(area.x+x,area.y+y,endx-x,endy-y).inset(INSET)
        outer.content(0) # rejects zones below our minimum, even before decorations
        result.append({'slot':len(result)+1,'outer':asdict(outer),'client':asdict(outer.content(bar)) if bar is not None else None})
    return result


def cursor_monitor(monitors,x,y):
    x,y=number(x,'cursor x'),number(y,'cursor y')
    hits=[m for m in monitors if m.logical.contains(x,y)]
    if len(hits)!=1: raise InvalidGeometry('cursor sem monitor único; use --monitor NOME')
    return hits[0]


def query(cmd):
    return json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j',cmd],text=True,timeout=5))


def report(m,bar):
    out={'monitor':m.name,'monitor_id':m.id,'workspace':m.workspace,'scale':m.scale,'transform':m.transform,'logical':asdict(m.logical),'usable':asdict(m.usable),'layouts':{}}
    for key in LAYOUTS:
        try: out['layouts'][key]={'available':True,'zones':geometry(m.usable,key,bar)}
        except InvalidGeometry as e: out['layouts'][key]={'available':False,'reason':str(e)}
    return out


def fake_monitor(**kw):
    m=dict(name='HDMI-A-1',id=1,x=0,y=0,width=1920,height=1080,scale=1,transform=0,reserved=[0,0,0,44],activeWorkspace={'id':2})
    m.update(kw); return Monitor.from_json(m)

class GeometryTests(unittest.TestCase):
    def setUp(self): self.m=fake_monitor(); self.a=self.m.usable
    def zones(self,k,bar=None,a=None): return geometry(a or self.a,k,bar)
    def rects(self,k,bar=None,a=None): return [tuple(z['outer'].values()) for z in self.zones(k,bar,a)]
    def test_two(self): self.assertEqual(self.rects('two-columns'),[(2,2,956,1032),(962,2,956,1032)])
    def test_three(self): self.assertEqual(self.rects('three-columns'),[(2,2,636,1032),(642,2,636,1032),(1282,2,636,1032)])
    def test_main(self): self.assertEqual(self.rects('main-plus-two'),[(2,2,956,1032),(962,2,956,514),(962,520,956,514)])
    def test_grid(self): self.assertEqual(self.rects('grid-2x2'),[(2,2,956,514),(962,2,956,514),(2,520,956,514),(962,520,956,514)])
    def test_odd_width(self): self.assertEqual(self.rects('two-columns',a=Rect(0,0,1921,1036))[-1],(962,2,957,1032))
    def test_odd_three(self): self.assertEqual([r[2] for r in self.rects('three-columns',a=Rect(0,0,1922,1036))],[636,637,637])
    def test_odd_height(self): self.assertEqual(self.rects('grid-2x2',a=Rect(0,0,1920,1037))[-1],(962,520,956,515))
    def test_offset(self): self.assertEqual(self.rects('two-columns',a=Rect(1920,0,1920,1036))[0],(1922,2,956,1032))
    def test_negative_offset(self): self.assertEqual(self.rects('two-columns',a=Rect(-1920,-1080,1920,1036))[0],(-1918,-1078,956,1032))
    def test_reservations(self): self.assertEqual(fake_monitor(reserved=[10,26,20,44]).usable,Rect(10,26,1890,1010))
    def test_scale(self): self.assertEqual(fake_monitor(width=2560,height=1440,scale=1.25).usable,Rect(0,0,2048,1108))
    def test_rotation(self): self.assertEqual(fake_monitor(transform=1).logical,Rect(0,0,1080,1920))
    def test_bar(self): self.assertEqual(self.zones('two-columns',26)[0]['client'],dict(x=2,y=28,w=956,h=1006))
    def test_unknown_bar(self): self.assertIsNone(self.zones('two-columns')[0]['client'])
    def test_too_small(self):
        with self.assertRaises(InvalidGeometry): self.zones('three-columns',a=Rect(0,0,600,500))
    def test_bar_too_large(self):
        with self.assertRaises(InvalidGeometry): self.zones('grid-2x2',400)
    def test_bad_bar(self):
        with self.assertRaises(InvalidGeometry): self.zones('two-columns',-1)
    def test_mirror(self): self.assertIsNone(fake_monitor(mirrorOf='HDMI-A-1'))
    def test_disabled(self): self.assertIsNone(fake_monitor(disabled=True))
    def test_bad_scale(self):
        with self.assertRaises(InvalidGeometry): fake_monitor(scale=0)
    def test_bad_reserved(self):
        with self.assertRaises(InvalidGeometry): fake_monitor(reserved=[0,0,0,1080])
    def test_cursor_seam(self): self.assertEqual(cursor_monitor([self.m,fake_monitor(name='DVI-D-1',id=0,x=1920)],1920,100).name,'DVI-D-1')
    def test_cursor_outside(self):
        with self.assertRaises(InvalidGeometry): cursor_monitor([self.m],1920,100)
    def test_cursor_overlap(self):
        with self.assertRaises(InvalidGeometry): cursor_monitor([self.m,self.m],100,100)
    def test_no_overlap(self):
        for k in LAYOUTS:
            rs=[Rect(**z['outer']) for z in self.zones(k)]
            for i,r in enumerate(rs):
                self.assertTrue(self.a.contains(r.x,r.y) and self.a.contains(r.x+r.w-1,r.y+r.h-1))
                for s in rs[i+1:]: self.assertTrue(r.x+r.w<=s.x or s.x+s.w<=r.x or r.y+r.h<=s.y or s.y+s.h<=r.y)
    def test_invalid_layout(self):
        with self.assertRaises(InvalidGeometry): self.zones('unknown')
    def test_report_unavailable(self): self.assertFalse(report(fake_monitor(width=600),None)['layouts']['three-columns']['available'])


def tests():
    result=unittest.TextTestRunner(verbosity=1,stream=sys.stderr).run(unittest.defaultTestLoader.loadTestsFromTestCase(GeometryTests))
    if not result.wasSuccessful(): raise RuntimeError('Testes de geometria falharam.')
    print(f'Geometria: {result.testsRun}/{result.testsRun} testes aprovados (simulação).',file=sys.stderr)



ADDRESS = re.compile(r'0x[0-9a-fA-F]+\Z')
MAX_PREFIX = 'desktop-v5-max_'
SNAP_PREFIX = 'desktop-v53-snap_'
SNAP = re.compile(r'desktop-v53-snap_(\d+)_(\d+)_(\d+)_(\d+)\Z')

def identity(w):
    a=w.get('address')
    v=w.get('stableId',w.get('stableID'))
    if not isinstance(a,str) or not ADDRESS.fullmatch(a): raise InvalidGeometry('endereço inválido')
    if isinstance(v,bool) or not isinstance(v,(str,int)): raise InvalidGeometry('stableId ausente')
    try: n=int(v,16) if isinstance(v,str) else v
    except ValueError as e: raise InvalidGeometry('stableId inválido') from e
    if n<=0: raise InvalidGeometry('stableId inválido')
    return a,n

def size_pair(raw):
    if not isinstance(raw,(list,tuple)) or len(raw)!=2: raise InvalidGeometry('dimensões inválidas')
    w,h=(integer(n,'dimensão') for n in raw)
    if not (1<=w<=65535 and 1<=h<=65535): raise InvalidGeometry('dimensões fora do limite')
    return w,h

def original_size(w):
    base=size_pair(w.get('size'))
    tags=w.get('tags',[])
    if not isinstance(tags,list) or any(not isinstance(t,str) for t in tags): raise InvalidGeometry('tags inválidas')
    if any(t.startswith(MAX_PREFIX) for t in tags): raise InvalidGeometry('Preencher: fora do primeiro teste')
    saved=[t for t in tags if t.startswith(SNAP_PREFIX)]
    if len(saved)>1: raise InvalidGeometry('memória ambígua')
    if saved:
        m=SNAP.fullmatch(saved[0])
        if not m: raise InvalidGeometry('tag de restauração inválida')
        ow,oh,sw,sh=map(int,m.groups())
        size_pair((ow,oh)); size_pair((sw,sh))
        if abs(base[0]-sw)<=3 and abs(base[1]-sh)<=8: return ow,oh
    return base

def eligible(w,m):
    identity(w)
    if w.get('monitor')!=m.id or (w.get('workspace') or {}).get('id')!=m.workspace or m.workspace<=0:
        raise InvalidGeometry('fora do workspace ativo do monitor')
    if not w.get('mapped') or not w.get('floating') or w.get('hidden') or w.get('pinned'):
        raise InvalidGeometry('janela não é floating visível e não fixada')
    if w.get('fullscreen')!=0 or w.get('fullscreenClient')!=0:
        raise InvalidGeometry('estado fullscreen/maximizado não suportado nesta etapa')
    if not supported_class(w):
        raise InvalidGeometry('classe especial, jogo conhecido ou identificador inválido')
    if type(w.get('xwayland')) is not bool:
        raise InvalidGeometry('backend da janela desconhecido')
    if not supported_title(w.get('title')):
        raise InvalidGeometry('janela sem título ou Picture-in-Picture excluída')
    original_size(w)

def decoration(w):
    a,_=identity(w)
    # REPL returns tostring(expression), unlike eval. This is a read-only plugin API.
    expr=f'hl.plugin.hyprbars.reserved_height(hl.get_window("address:{a}").address)'
    raw=subprocess.check_output(['/usr/bin/hyprctl','repl',expr],text=True,timeout=5).strip()
    if not re.fullmatch(r'\d+(?:\.0+)?',raw): raise InvalidGeometry(f'Omarchy não retornou uma altura numérica: {raw[:160]!r}')
    bar=int(float(raw))
    if not 0<=bar<=256: raise InvalidGeometry('reserva da title bar fora do limite')
    return bar

def make_plan(w,m,key,slot,bar):
    eligible(w,m)
    zones=geometry(m.usable,key,bar)
    if slot<1 or slot>len(zones): raise InvalidGeometry('slot fora do layout')
    z=zones[slot-1]; client=z['client']; original=original_size(w)
    a,sid=identity(w)
    return {'address':a,'stable_id':format(sid,'x'),'class':w.get('class'),'monitor':m.name,'workspace':m.workspace,'layout':key,'slot':slot,'titlebar':bar,'outer':z['outer'],'client':client,'original':list(original),'proposed_tag':SNAP_PREFIX+'_'.join(map(str,(*original,client['w'],client['h'])))}

def snapshot():
    raw=query('monitors'); clients=query('clients')
    if not isinstance(raw,list) or not isinstance(clients,list): raise InvalidGeometry('resposta JSON inválida')
    mons=[m for v in raw if (m:=Monitor.from_json(v)) is not None]
    return mons,clients

def mock_window(**kw):
    w=dict(address='0x1234',stableId=0x1800004e,monitor=1,workspace={'id':2},mapped=True,floating=True,hidden=False,pinned=False,xwayland=False,fullscreen=0,fullscreenClient=0,**{'class':'kitty'},title='Terminal',size=[913,574],tags=[])
    w.update(kw); return w

class WindowTests(unittest.TestCase):
    def setUp(self): self.m=fake_monitor(); self.w=mock_window()
    def test_titlebar(self): self.assertEqual(make_plan(self.w,self.m,'grid-2x2',1,26)['client'],dict(x=2,y=28,w=956,h=488))
    def test_csd(self): self.assertEqual(make_plan(self.w,self.m,'grid-2x2',4,0)['client'],dict(x=962,y=520,w=956,h=514))
    def test_three(self): self.assertEqual(make_plan(self.w,self.m,'three-columns',3,26)['client'],dict(x=1282,y=28,w=636,h=1006))
    def test_tag(self): self.assertEqual(make_plan(self.w,self.m,'grid-2x2',1,26)['proposed_tag'],'desktop-v53-snap_913_574_956_488')
    def test_existing_snap(self): self.assertEqual(original_size(mock_window(size=[956,488],tags=['desktop-v53-snap_913_574_956_488'])),(913,574))
    def test_tolerance(self): self.assertEqual(original_size(mock_window(size=[957,480],tags=['desktop-v53-snap_913_574_956_488'])),(913,574))
    def test_manual_resize(self): self.assertEqual(original_size(mock_window(size=[700,500],tags=['desktop-v53-snap_913_574_956_488'])),(700,500))
    def test_max(self): self.assertRaises(InvalidGeometry,eligible,mock_window(tags=['desktop-v5-max_0_0_913_574']),self.m)
    def test_fullscreen(self): self.assertRaises(InvalidGeometry,eligible,mock_window(fullscreen=2),self.m)
    def test_other_monitor(self): self.assertRaises(InvalidGeometry,eligible,mock_window(monitor=0),self.m)
    def test_other_workspace(self): self.assertRaises(InvalidGeometry,eligible,mock_window(workspace={'id':1}),self.m)
    def test_hidden(self): self.assertRaises(InvalidGeometry,eligible,mock_window(hidden=True),self.m)
    def test_pinned(self): self.assertRaises(InvalidGeometry,eligible,mock_window(pinned=True),self.m)
    def test_not_floating(self): self.assertRaises(InvalidGeometry,eligible,mock_window(floating=False),self.m)
    def test_ambiguous(self): self.assertRaises(InvalidGeometry,original_size,mock_window(tags=['desktop-v53-snap_1_1_2_2','desktop-v53-snap_2_2_3_3']))
    def test_wrong_slot(self): self.assertRaises(InvalidGeometry,make_plan,self.w,self.m,'two-columns',3,0)
    def test_bad_address(self): self.assertRaises(InvalidGeometry,identity,mock_window(address='bad'))
    def test_missing_stable(self): self.assertRaises(InvalidGeometry,identity,mock_window(stableId=None))
    def test_decoration_valid(self):
        with patch('subprocess.check_output',return_value='26\n') as call:
            self.assertEqual(decoration(self.w),26)
            self.assertEqual(call.call_args.args[0][1],'repl')
    def test_decoration_invalid(self):
        with patch('subprocess.check_output',return_value='error: unknown plugin'):
            self.assertRaises(InvalidGeometry,decoration,self.w)


# Reuse the already validated geometry and memory format. No plugin changes.
import time

# General policy, not an app allowlist. Exact class identity is still preserved
# in the registry; normalization below is only for the exclusion policy.
def ascii_lower(s):
    return s.translate(str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz'))

def supported_class(w):
    cls=w.get('class')
    if not isinstance(cls,str) or not cls or len(cls.encode('utf-8','surrogatepass'))>512:
        return False
    if any(ord(c)<32 or ord(c)==127 for c in cls) or cls.strip(' ')!=cls:
        return False
    c=ascii_lower(cls)
    return not (c in ('gamescope','steam_proton','plasmashell','org.kde.plasmashell')
                or c.startswith('steam_app_') or c.endswith('.exe')
                or 'quickshell' in c or 'xdg-desktop-portal' in c)

def supported_title(title):
    if not isinstance(title,str) or not title.strip(' \t\r\n\v\f'):
        return False
    t=ascii_lower(title)
    return not any(p in t for p in ('picture-in-picture','picture in picture','picture_in_picture'))

def rect_of(w):
    at=w.get('at')
    if not isinstance(at,list) or len(at)!=2: raise InvalidGeometry('posição inválida')
    return Rect(integer(at[0],'x'),integer(at[1],'y'),*size_pair(w.get('size')))

def current_window(a):
    rows=query('clients')
    matches=[w for w in rows if w.get('address')==a]
    if len(matches)!=1: raise InvalidGeometry('janela não encontrada ou ambígua')
    return matches[0]

def snap_tags(w):
    return sorted(t for t in w.get('tags',[]) if t.startswith(SNAP_PREFIX))

def check_target(w, before, m):
    if identity(w)!=identity(before): raise InvalidGeometry('identidade mudou')
    eligible(w,m)
    if w.get('class')!=before.get('class'): raise InvalidGeometry('classe mudou')

def lua_quote(s):
    # Only use this for ASCII validated selectors, tags, and monitor names.
    if not isinstance(s,str) or not re.fullmatch(r'[A-Za-z0-9_.:+-]+',s):
        raise InvalidGeometry('texto Lua não permitido')
    return json.dumps(s)

def guard(w,m,bar=None):
    r=rect_of(w); a,_=identity(w)
    tags=snap_tags(w)
    wanted=lua_quote(tags[0]) if tags else 'nil'
    # Parenthesize signed numbers: Lua interprets adjacent minus signs as a comment.
    code=f"""local id={lua_quote('address:'+a)}
local w=hl.get_window(id)
assert(w and w.floating and not w.pinned and w.monitor and w.monitor.name=={lua_quote(m.name)}, 'target changed')
assert(w.fullscreen==0 and w.fullscreen_client==0, 'state changed')
assert(math.abs(w.at.x - ({r.x}))<=1 and math.abs(w.at.y - ({r.y}))<=1 and math.abs(w.size.x - ({r.w}))<=1 and math.abs(w.size.y - ({r.h}))<=1, 'geometry changed')
local previous=nil
for _,t in ipairs(w.tags or {{}}) do
    assert(t:sub(1,#'desktop-v5-max_')~='desktop-v5-max_', 'target maximized')
    if t:sub(1,#'desktop-v53-snap_')=='desktop-v53-snap_' then assert(previous==nil,'ambiguous tag'); previous=t end
end
assert(previous=={wanted}, 'memory changed')
"""
    if bar is not None:
        code+=f"assert(hl.plugin.hyprbars.reserved_height(w.address)=={bar}, 'decoration changed')\n"
    return code

def move_code(w,m,dest,bar=None):
    return guard(w,m,bar)+f"""hl.dispatch(hl.dsp.window.resize({{window=id,x={dest.w},y={dest.h},relative=false}}))
hl.dispatch(hl.dsp.window.move({{window=id,x={dest.x},y={dest.y},relative=false}}))
"""

def tag_code(w,m,new_tag):
    old=snap_tags(w)
    code=guard(w,m)
    # Add first: preserve old memory if addition fails. Verify final state from IPC.
    if new_tag and new_tag not in old:
        if not SNAP.fullmatch(new_tag): raise InvalidGeometry('tag inválida')
        code+=f"hl.dispatch(hl.dsp.window.tag({{window=id,tag={lua_quote('+'+new_tag)}}}))\n"
    for t in old:
        if t!=new_tag:
            code+=f"hl.dispatch(hl.dsp.window.tag({{window=id,tag={lua_quote('-'+t)}}}))\n"
    return code

def evaluate(code):
    r=subprocess.run(['/usr/bin/hyprctl','eval',code],text=True,capture_output=True,timeout=5)
    if r.returncode or r.stdout.strip().lower()!='ok':
        raise RuntimeError('eval não confirmado: '+(r.stdout+' '+r.stderr).strip()[:500])

def fits(actual,target):
    return (abs(actual.x-target.x)<=3 and abs(actual.y-target.y)<=3
            and abs(actual.w-target.w)<=3 and abs(actual.h-target.h)<=3
            and abs(actual.x+actual.w-target.x-target.w)<=4
            and abs(actual.y+actual.h-target.y-target.h)<=4)

def wait_rect(a,before,m,target,timeout=1.2):
    end=time.monotonic()+timeout
    while True:
        w=current_window(a); check_target(w,before,m)
        if fits(rect_of(w),target): return w
        if time.monotonic()>=end: raise InvalidGeometry(f'geometria não confirmada: {rect_of(w)}; esperada: {target}')
        time.sleep(.05)

def monitor_unchanged(m):
    now=[Monitor.from_json(v) for v in query('monitors')]
    if m not in now: raise InvalidGeometry('monitor/workspace/área útil mudou')

def apply_one(before,m,plan):
    a,_=identity(before); old=rect_of(before); dest=Rect(**plan['client']); bar=plan['titlebar']
    if not supported_class(before): raise InvalidGeometry('classe fora da política de elegibilidade')
    eligible(before,m)
    if plan['original']!=list(original_size(before)): raise InvalidGeometry('memória do plano mudou')
    monitor_unchanged(m)
    w=current_window(a); check_target(w,before,m)
    if rect_of(w)!=old or snap_tags(w)!=snap_tags(before): raise InvalidGeometry('estado mudou antes de aplicar')
    expected=None; attempted=False; confirmed=None
    try:
        attempted=True
        evaluate(move_code(w,m,dest,bar))
        w=wait_rect(a,before,m,dest)
        confirmed=rect_of(w)
        if snap_tags(w)!=snap_tags(before): raise InvalidGeometry('tag mudou durante posicionamento')
        if decoration(w)!=bar: raise InvalidGeometry('decoração mudou')
        monitor_unchanged(m)
        expected=SNAP_PREFIX+'_'.join(map(str,(*plan['original'],confirmed.w,confirmed.h)))
        evaluate(tag_code(w,m,expected))
        final=current_window(a); check_target(final,before,m)
        if snap_tags(final)!=[expected] or not fits(rect_of(final),dest): raise InvalidGeometry('tag/geometria final não confirmada')
        print(f'APLICADO: {a} | {rect_of(final)} | tag={expected}')
        return final
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as e:
        # Recovery is intentionally conservative. Never touch another window,
        # a changed workspace, or an unrecognized rectangle/state.
        if attempted:
            try:
                monitor_unchanged(m)
                w=current_window(a); check_target(w,before,m)
                now=rect_of(w); tags=snap_tags(w)
                previous=snap_tags(before)
                allowed_tags=[previous]+([[expected]] if expected else [])
                known_rect=(now==old or fits(now,dest) or (confirmed is not None and now==confirmed))
                if tags not in allowed_tags or not known_rect:
                    raise InvalidGeometry(f'estado intermediário não reconhecido: {now}, tags={tags}')
                if tags!=previous:
                    evaluate(tag_code(w,m,previous[0] if previous else None)); w=current_window(a); check_target(w,before,m)
                    if snap_tags(w)!=previous: raise InvalidGeometry('memória anterior não recuperada')
                if rect_of(w)!=old:
                    evaluate(move_code(w,m,old)); w=wait_rect(a,before,m,old)
                if snap_tags(w)!=previous or not fits(rect_of(w),old): raise InvalidGeometry('recuperação não confirmada')
                print('RECUPERAÇÃO: geometria anterior confirmada.',file=sys.stderr)
            except Exception as recovery:
                print(f'RECUPERAÇÃO NÃO CONFIRMADA: {recovery}. Não haverá nova tentativa automática.',file=sys.stderr)
        raise RuntimeError(str(e)) from e

class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor(); self.w=mock_window(at=[100,100]); self.d=Rect(2,28,956,488)
    def test_move(self):
        code=move_code(self.w,self.m,self.d,26)
        self.assertIn('x=956,y=488,relative=false',code); self.assertIn('x=2,y=28,relative=false',code)
        self.assertIn('reserved_height(w.address)==26',code)
    def test_tag(self):
        code=tag_code(self.w,self.m,'desktop-v53-snap_913_574_956_488')
        self.assertIn('+desktop-v53-snap_913_574_956_488',code)
        self.assertNotIn('window.resize',code)
    def test_bad_tag(self):
        with self.assertRaises(InvalidGeometry): tag_code(self.w,self.m,'bad')
    def test_bad_quote(self):
        with self.assertRaises(InvalidGeometry): lua_quote('a";bad')
    def test_fit(self): self.assertTrue(fits(Rect(3,29,955,487),self.d))
    def test_no_fit(self): self.assertFalse(fits(Rect(2,28,956,550),self.d))
    def test_no_fit_edge(self): self.assertFalse(fits(Rect(5,31,959,491),self.d))
    def test_identity_change(self):
        with self.assertRaises(InvalidGeometry): check_target(mock_window(stableId=123),self.w,self.m)
    def test_reject_steam(self):
        w=mock_window(at=[100,100],**{'class':'steam_app_123'})
        with self.assertRaises(InvalidGeometry): apply_one(w,self.m,make_plan(w,self.m,'grid-2x2',1,26))
    def test_reject_invalid_snap(self):
        w=mock_window(at=[100,100],tags=['desktop-v53-snap_invalid'])
        with self.assertRaises(InvalidGeometry): make_plan(w,self.m,'grid-2x2',1,26)
    def test_apply(self):
        p=make_plan(self.w,self.m,'grid-2x2',1,26)
        placed=dict(self.w,at=[2,28],size=[956,488]); tagged=dict(placed,tags=[p['proposed_tag']])
        from unittest.mock import Mock
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.w,tagged]),patch(__name__+'.wait_rect',return_value=placed),patch(__name__+'.decoration',return_value=26),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
            self.assertEqual(apply_one(self.w,self.m,p),tagged); self.assertEqual(ev.call_count,2)

# v0.5.5.1.2: batch placement, using the validated single-window implementation.

def assignments(values,layout):
    if not 2 <= len(values) <= len(LAYOUTS[layout]):
        raise InvalidGeometry('informe de 2 até o número de slots do layout')
    result={}; seen=set()
    for value in values:
        match=re.fullmatch(r'([1-4])=(0x[0-9a-fA-F]+)',value)
        if not match: raise InvalidGeometry('use --slot NUMERO=0xENDERECO')
        slot=int(match[1]); address=match[2].lower()
        if slot>len(LAYOUTS[layout]) or slot in result or address in seen:
            raise InvalidGeometry('slot fora do layout, slot repetido ou janela repetida')
        result[slot]=address; seen.add(address)
    return dict(sorted(result.items()))


def validate_ready(w,before,m,bar):
    check_target(w,before,m)
    if not supported_class(w):
        raise InvalidGeometry('classe fora da política de elegibilidade')
    if snap_tags(w)!=snap_tags(before):
        raise InvalidGeometry('memória mudou desde a pré-validação')
    if rect_of(w)!=rect_of(before): raise InvalidGeometry('geometria mudou desde a pré-validação')
    if decoration(w)!=bar: raise InvalidGeometry('decoração mudou desde a pré-validação')


RESIZE_SYNC_NAME = "snap-layout-resize-sync"
RESIZE_SYNC_VERSION = "0.5.5.1.6.4"
RESIZE_SYNC_HYPRLAND = "0.57.2"


class ResizeSyncError(InvalidGeometry):
    pass


def resize_ipc(*args):
    result = subprocess.run(
        ["/usr/bin/hyprctl", *args], capture_output=True, text=True, timeout=5
    )
    if result.returncode:
        detail = " ".join((result.stdout + " " + result.stderr).split())
        raise ResizeSyncError(detail[:340] or f"Hyprland IPC exited with status {result.returncode}.")
    return result.stdout.strip()


def require_resize_sync():
    probe = ('(function() local m=hl.plugin and hl.plugin.snaplayout; '
             'return m and type(m.target_info)=="function" and "ready" or "missing" end)()')
    if resize_ipc("repl", probe) != "ready":
        raise ResizeSyncError("Resize Sync API is unavailable. Check snap-layout-resize-sync with hyprctl plugin list.")


def resize_sync_version():
    plugins = resize_ipc("plugin", "list")
    match = re.search(rf"^Plugin {re.escape(RESIZE_SYNC_NAME)} by [^\n]*:\s*"
                      r"Handle:[^\n]*\s+Version:\s*(\S+)", plugins, re.M)
    return match[1] if match else None


def resize_sync_session():
    version = json.loads(resize_ipc("-j", "version"))
    commit = version.get("commit") or version.get("hash") or ""
    if not re.fullmatch(r"[a-fA-F0-9]{7,64}", commit):
        raise ResizeSyncError("Could not identify the current Hyprland build.")
    return str(version.get("version", "")).removeprefix("v"), commit


def load_resize_sync(binary, expected_commit):
    if resize_sync_version() is not None:
        require_resize_sync()
        return
    version, commit = resize_sync_session()
    if version != RESIZE_SYNC_HYPRLAND or commit != expected_commit:
        raise ResizeSyncError("Hyprland build changed. Revalidate Resize Sync before loading it.")
    path = Path(binary)
    if (not path.is_absolute() or path.name != RESIZE_SYNC_NAME + ".so"
            or not path.is_file() or not path.stat().st_size or path.stat().st_uid != os.getuid()):
        raise ResizeSyncError("The local Resize Sync binary is unavailable.")
    response = resize_ipc("plugin", "load", str(path))
    if resize_sync_version() != RESIZE_SYNC_VERSION:
        raise ResizeSyncError(f"Resize Sync {RESIZE_SYNC_VERSION} was not confirmed. {response[:160]}")
    require_resize_sync()


def target_info(w):
    address, stable_id = identity(w)
    label = w.get("class") or address
    expr = f'hl.plugin.snaplayout.target_info("{address}","{stable_id:x}")'
    for wait in (0, 0.10, 0.20, 0.25):
        if wait:
            time.sleep(wait)
        try:
            raw = resize_ipc("repl", expr)
        except ResizeSyncError as err:
            detail = str(err)
            if "snaplayout" in detail or "target_info" in detail:
                try:
                    require_resize_sync()
                except ResizeSyncError as dependency:
                    raise ResizeSyncError(f"{dependency} Lua response: {detail}") from err
            raise ResizeSyncError(f"{label}: Resize Sync could not read size limits. {detail}") from err
        if raw != "nil":
            break
    if raw == "nil":
        raise ResizeSyncError(f"{label}: Resize Sync could not verify a floating, resizable window.")
    try:
        info = json.loads(raw)
        if not isinstance(info, dict):
            raise ValueError()
        for key in ("min", "max"):
            if len(info[key]) != 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0
                                              for v in info[key]):
                raise ValueError()
    except (KeyError, ValueError, TypeError) as err:
        raise ResizeSyncError(f"{label}: Resize Sync returned invalid size limits.") from err
    return info


def window_bounds(w):
    info=target_info(w)
    if not w['xwayland']:
        return info
    xid=info.get('xid')
    if type(xid) is not int or not 0<xid<2**32:
        raise InvalidGeometry('XID não confirmado')
    raw=subprocess.check_output(['xprop','-id',hex(xid),'_NET_WM_WINDOW_TYPE',
                                'WM_TRANSIENT_FOR','WM_NORMAL_HINTS'],
                               env=dict(os.environ,LC_ALL='C'),text=True,timeout=5)
    lines=[line.strip() for line in raw.splitlines()]
    if '_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL' not in lines or not any(
            re.fullmatch(r'WM_TRANSIENT_FOR:\s+not found\.',line) for line in lines):
        raise InvalidGeometry('janela X11 normal sem pai não confirmada')
    for key,label,combine in [('min','minimum',max),('max','maximum',min)]:
        match=re.search(r'program specified '+label+r' size: (\d+) by (\d+)',raw)
        if match:
            info[key]=[combine(v,int(h)) for v,h in zip(info[key],match.groups())]
    return info

def distribute(preferred, lows, highs):
    if any(lo>hi for lo,hi in zip(lows,highs)) or not sum(lows)<=sum(preferred)<=sum(highs):
        raise InvalidGeometry('limites dos clientes incompatíveis com a área útil')
    sizes=[max(lo,min(hi,n)) for n,lo,hi in zip(preferred,lows,highs)]
    delta=sum(preferred)-sum(sizes)
    while delta:
        step=1 if delta>0 else -1
        candidates=[i for i,n in enumerate(sizes) if lows[i]<=n+step<=highs[i]]
        share=max(1,abs(delta)//len(candidates))
        for i in candidates:
            limit=highs[i] if step>0 else lows[i]
            change=step*min(share,abs(delta),abs(limit-sizes[i]))
            sizes[i]+=change
            delta-=change
    return sizes

def adapt_layout(jobs,area):
    layout=jobs[0][1]['layout']
    zones=geometry(area,layout,0)
    bounds={p['slot']:window_bounds(w) for w,p in jobs}
    for axis,(pos,dim) in enumerate((('x','w'),('y','h'))):
        # Each coordinate interval is a shared track. Principal + duas has
        # one full-height slot spanning both row tracks.
        intervals=sorted({(z['outer'][pos],z['outer'][pos]+z['outer'][dim]) for z in zones})
        tracks=[i for i in intervals if not any(i!=j and i[0]<=j[0] and j[1]<=i[1] for j in intervals)]
        pref=[b-a for a,b in tracks]
        lows=[MIN_CLIENT]*len(tracks)
        highs=[32768]*len(tracks)
        members=[]
        for _,p in jobs:
            original=zones[p['slot']-1]['outer']
            interval=(original[pos],original[pos]+original[dim])
            bar=p['titlebar'] if axis==1 else 0
            limits=bounds[p['slot']]
            lo=max(MIN_CLIENT,math.ceil(limits['min'][axis]))+bar
            hi=math.floor(limits['max'][axis])+bar
            if interval not in tracks:
                if not lo<=original[dim]<=hi:
                    raise InvalidGeometry('slot integral incompatível com os limites do cliente')
                continue
            i=tracks.index(interval)
            lows[i]=max(lows[i],lo)
            highs[i]=min(highs[i],hi)
            members.append((p,i,bar))
        sizes=distribute(pref,lows,highs)
        for p,i,bar in members:
            start=tracks[i][0]+sum(sizes[:i])-sum(pref[:i])
            p['outer'].update({pos:start,dim:sizes[i]})
            p['client'].update({pos:start+bar,dim:sizes[i]-bar})
    for _,p in jobs:
        p['proposed_tag']=SNAP_PREFIX+'_'.join(map(str,(*p['original'],p['client']['w'],p['client']['h'])))

def prepare_batch(m,clients,layout,slots):
    jobs=[]; stable=set()
    for slot,address in slots.items():
        matches=[w for w in clients if w.get('address','').lower()==address]
        if len(matches)!=1: raise InvalidGeometry(f'janela ausente ou ambígua: {address}')
        before=matches[0]; eligible(before,m)
        if identity(before)[1] in stable: raise InvalidGeometry('identidade repetida')
        stable.add(identity(before)[1])
        if not supported_class(before):
            raise InvalidGeometry('somente janelas normais elegíveis')
        bar=decoration(before)
        current=current_window(identity(before)[0]); validate_ready(current,before,m,bar)
        jobs.append((before,make_plan(before,m,layout,slot,bar)))
    if any(w["xwayland"] for w,p in jobs) and m.scale!=1:
        raise InvalidGeometry("XWayland experimental requer escala 1 para comparar os limites X11")
    adapt_layout(jobs,m.usable)
    monitor_unchanged(m)
    return jobs


def rollback_one(before,placed,m):
    a,_=identity(before); monitor_unchanged(m)
    current=current_window(a); check_target(current,before,m)
    # Do not overwrite independent movement/resize/state changes after placement.
    if rect_of(current)!=rect_of(placed) or snap_tags(current)!=snap_tags(placed):
        raise InvalidGeometry('estado alterado após aplicação; recuperação automática recusada')
    old=rect_of(before)
    if rect_of(current)!=old:
        evaluate(move_code(current,m,old)); current=wait_rect(a,before,m,old)
    if snap_tags(current)!=snap_tags(placed): raise InvalidGeometry('memória mudou durante recuperação')
    previous=snap_tags(before)
    evaluate(tag_code(current,m,previous[0] if previous else None))
    final=current_window(a); check_target(final,before,m)
    if snap_tags(final)!=previous or not fits(rect_of(final),old): raise InvalidGeometry('recuperação não confirmada')
    print(f'RECUPERADO: {a} | {rect_of(final)}',file=sys.stderr)


def apply_batch(m,jobs):
    # All initial checks before first dispatch. Each individual application also rechecks.
    monitor_unchanged(m)
    for before,plan in jobs:
        validate_ready(current_window(identity(before)[0]),before,m,plan['titlebar'])
    done=[]
    try:
        for before,plan in jobs:
            validate_ready(current_window(identity(before)[0]),before,m,plan['titlebar'])
            final=apply_one(before,m,plan)
            done.append((before,final,plan))
        monitor_unchanged(m)
        for before,placed,plan in done:
            final=current_window(identity(before)[0]); check_target(final,before,m)
            if not fits(rect_of(final),Rect(**plan['client'])) or snap_tags(final)!=snap_tags(placed) or decoration(final)!=plan['titlebar']:
                raise InvalidGeometry('validação final do grupo falhou')
    except (Exception,KeyboardInterrupt) as exc:
        # apply_one already attempts recovery of its own failed operation.
        errors=[]
        for before,placed,_ in reversed(done):
            try: rollback_one(before,placed,m)
            except Exception as recovery:
                errors.append(f'{identity(before)[0]}: {recovery}')
        for error in errors: print('RECUPERAÇÃO NÃO CONFIRMADA: '+error,file=sys.stderr)
        raise RuntimeError(f'aplicação em grupo interrompida: {exc}; confira o estado das janelas e os registros de recuperação') from exc
    print(f'GRUPO CONFIRMADO: {len(done)}/{len(jobs)} janelas | {m.name} | workspace {m.workspace}')
    return done


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor(); self.a=mock_window(at=[100,100]); self.b=mock_window(address='0x5678',stableId=0x1800004f,at=[200,200])
        self.jobs=[(w,make_plan(w,self.m,'two-columns',i,26)) for i,w in enumerate([self.a,self.b],1)]
        self.placed=[dict(w,at=[p['client']['x'],p['client']['y']],size=[p['client']['w'],p['client']['h']],tags=[p['proposed_tag']]) for w,p in self.jobs]
    def test_assignments(self): self.assertEqual(assignments(['2=0x5678','1=0x1234'],'two-columns'),{1:'0x1234',2:'0x5678'})
    def test_duplicate_slot(self): self.assertRaises(InvalidGeometry,assignments,['1=0x1234','1=0x5678'],'two-columns')
    def test_duplicate_window(self): self.assertRaises(InvalidGeometry,assignments,['1=0x1234','2=0x1234'],'two-columns')
    def test_out_of_range(self): self.assertRaises(InvalidGeometry,assignments,['1=0x1234','3=0x5678'],'two-columns')
    def test_bad_assignment(self): self.assertRaises(InvalidGeometry,assignments,['1=bad','2=0x5678'],'two-columns')
    def test_single(self): self.assertRaises(InvalidGeometry,assignments,['1=0x1234'],'two-columns')
    def test_prepare(self):
        with patch(__name__+'.decoration',return_value=26),patch(__name__+'.current_window',side_effect=[self.a,self.b]),patch(__name__+'.monitor_unchanged'):
            self.assertEqual(prepare_batch(self.m,[self.a,self.b],'two-columns',{1:'0x1234',2:'0x5678'}),self.jobs)
    def test_wrong_monitor(self):
        with patch(__name__+'.decoration',return_value=26),patch(__name__+'.current_window',return_value=self.a),patch(__name__+'.monitor_unchanged'):
            self.assertRaises(InvalidGeometry,prepare_batch,self.m,[self.a,dict(self.b,monitor=0)],'two-columns',{1:'0x1234',2:'0x5678'})
    def test_preflight_stops_all(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.a,dict(self.b,at=[9,9])]),patch(__name__+'.decoration',return_value=26),patch(__name__+'.apply_one') as apply:
            self.assertRaises(InvalidGeometry,apply_batch,self.m,self.jobs); apply.assert_not_called()
    def test_group_success(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.a,self.b,self.a,self.b,*self.placed]),patch(__name__+'.decoration',return_value=26),patch(__name__+'.apply_one',side_effect=self.placed) as apply,patch('builtins.print'):
            apply_batch(self.m,self.jobs); self.assertEqual(apply.call_count,2)
    def test_second_failure(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.a,self.b,self.a,self.b]),patch(__name__+'.decoration',return_value=26),patch(__name__+'.apply_one',side_effect=[self.placed[0],RuntimeError('falha')]),patch(__name__+'.rollback_one') as rollback:
            self.assertRaises(RuntimeError,apply_batch,self.m,self.jobs); rollback.assert_called_once_with(self.a,self.placed[0],self.m)
    def test_rollback_changed(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',return_value=dict(self.placed[0],at=[50,50])),patch(__name__+'.evaluate') as ev:
            self.assertRaises(InvalidGeometry,rollback_one,self.a,self.placed[0],self.m); ev.assert_not_called()
    def test_rollback_success(self):
        moved=dict(self.a,tags=self.placed[0]['tags'])
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.placed[0],self.a]),patch(__name__+'.wait_rect',return_value=moved),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
            rollback_one(self.a,self.placed[0],self.m); self.assertEqual(ev.call_count,2)


# v0.5.5.1.3: session-local registry. Never used to move a window yet.
@contextmanager
def registry_lock():
    runtime=os.environ.get('XDG_RUNTIME_DIR','')
    instance=os.environ.get('HYPRLAND_INSTANCE_SIGNATURE','')
    if not runtime or not os.path.isabs(runtime) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',instance):
        raise InvalidGeometry('sessão Hyprland não identificada')
    root=Path(runtime)
    if root.stat().st_uid!=os.getuid(): raise InvalidGeometry('runtime pertence a outro usuário')
    directory=root/'snap-layout-manager'/instance
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid!=os.getuid() or directory.stat().st_mode&0o077:
        raise InvalidGeometry('diretório de registro inseguro')
    with open(directory/'groups.lock','a',encoding='utf-8') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        yield directory/'groups.json'


def load_registry(path):
    if not path.exists(): return {'version':1,'groups':[]}
    if path.is_symlink() or path.stat().st_size>1024*1024: raise InvalidGeometry('registro inválido')
    data=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data,dict) or data.get('version')!=1 or not isinstance(data.get('groups'),list):
        raise InvalidGeometry('versão/estrutura de registro inválida')
    ids=set(); members=set()
    for g in data['groups']:
        if not isinstance(g,dict) or not re.fullmatch(r'[0-9a-f]{32}',str(g.get('id',''))) or g['id'] in ids or g.get('layout') not in LAYOUTS or not isinstance(g.get('members'),list):
            raise InvalidGeometry('grupo inválido')
        ids.add(g['id']); slots=set()
        if not 2<=len(g['members'])<=len(LAYOUTS[g['layout']]): raise InvalidGeometry('quantidade inválida')
        for v in g['members']:
            if not isinstance(v,dict) or not isinstance(v.get('address'),str) or not ADDRESS.fullmatch(v['address']) or not re.fullmatch(r'[0-9a-f]+',str(v.get('stable_id',''))) or not isinstance(v.get('slot'),int) or not 1<=v['slot']<=len(LAYOUTS[g['layout']]) or v['slot'] in slots or not isinstance(v.get('tag'),str) or not SNAP.fullmatch(v['tag']):
                raise InvalidGeometry('membro inválido')
            slots.add(v['slot']); key=(v['address'],v['stable_id'])
            if key in members: raise InvalidGeometry('membro duplicado entre grupos')
            members.add(key)
            Rect(**v['client']); Rect(**v['outer'])
    return data


def save_registry(path,data):
    # Atomic replacement, never overwrite an existing registry on parse failure.
    fd,tmp=tempfile.mkstemp(prefix='.groups-',dir=path.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2); f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def make_group(m,done):
    members=[]
    for before,final,p in done:
        check_target(final,before,m)
        a,sid=identity(final); r=rect_of(final); tags=snap_tags(final)
        if len(tags)!=1 or not SNAP.fullmatch(tags[0]): raise InvalidGeometry('tag final inválida')
        ow,oh,sw,sh=map(int,SNAP.fullmatch(tags[0]).groups())
        if [ow,oh]!=p['original'] or not fits(r,Rect(**p['client'])) or abs(r.w-sw)>3 or abs(r.h-sh)>8:
            raise InvalidGeometry('memória/posição final incompatível')
        bar=p['titlebar']
        members.append({'slot':p['slot'],'address':a,'stable_id':format(sid,'x'),'class':final['class'],'titlebar':bar,'original':[ow,oh],'tag':tags[0],'client':asdict(r),'outer':asdict(Rect(r.x,r.y-bar,r.w,r.h+bar))})
    return {'id':uuid.uuid4().hex,'layout':done[0][2]['layout'],'monitor':asdict(m),'members':members}


def member_state(group,member,mons,clients):
    rows=[w for w in clients if w.get('address')==member['address']]
    if len(rows)!=1: return 'AUSENTE'
    w=rows[0]
    try:
        if format(identity(w)[1],'x')!=member['stable_id'] or w.get('class')!=member['class']: return 'IDENTIDADE ALTERADA'
        if not supported_class(w) or (type(w.get('xwayland')) is not bool) or not supported_title(w.get('title')) or not w.get('mapped') or not w.get('floating') or w.get('hidden') or w.get('pinned') or w.get('fullscreen')!=0 or w.get('fullscreenClient')!=0: return 'ESTADO ALTERADO'
        gm=group['monitor']
        if w.get('monitor')!=gm['id'] or (w.get('workspace') or {}).get('id')!=gm['workspace']: return 'DESVINCULADA'
        if snap_tags(w)!=[member['tag']]: return 'MEMÓRIA ALTERADA'
        if not fits(rect_of(w),Rect(**member['client'])): return 'GEOMETRIA ALTERADA'
        matches=[m for m in mons if m.name==gm['name'] and m.id==gm['id']]
        if len(matches)!=1: return 'MONITOR INDISPONÍVEL'
        current=matches[0]
        if current.workspace!=gm['workspace']: return 'WORKSPACE INATIVO'
        if asdict(current)!=gm: return 'ÁREA ÚTIL ALTERADA'
        if decoration(w)!=member['titlebar']: return 'DECORAÇÃO ALTERADA'
        return 'CONFIRMADA'
    except (ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError,OSError): return 'ESTADO NÃO CONFIRMADO'


def register_group(data,group):
    # A fixed layout cannot retain a partial membership when a member is reapplied.
    keys={(v['address'],v['stable_id']) for v in group['members']}
    kept=[g for g in data['groups'] if not any((v['address'],v['stable_id']) in keys for v in g['members'])]
    return dict(data,groups=kept+[group])


class RegistryTests(unittest.TestCase):
    def setUp(self):
        b=BatchTests(); b.setUp(); self.m=b.m; self.done=[(w,f,p) for (w,p),f in zip(b.jobs,b.placed)]; self.group=make_group(self.m,self.done); self.v=self.group['members'][0]; self.w=self.done[0][1]
    def test_actual_geometry(self): self.assertEqual(self.v['client'],asdict(rect_of(self.w)))
    def test_original(self): self.assertEqual(self.v['original'],[913,574])
    def test_tag(self): self.assertEqual(self.v['tag'],snap_tags(self.w)[0])
    def test_confirmed(self):
        with patch(__name__+'.decoration',return_value=26): self.assertEqual(member_state(self.group,self.v,[self.m],[self.w]),'CONFIRMADA')
    def test_missing(self): self.assertEqual(member_state(self.group,self.v,[self.m],[]),'AUSENTE')
    def test_reused_address(self): self.assertEqual(member_state(self.group,self.v,[self.m],[dict(self.w,stableId=123)]),'IDENTIDADE ALTERADA')
    def test_moved(self): self.assertEqual(member_state(self.group,self.v,[self.m],[dict(self.w,at=[50,50])]),'GEOMETRIA ALTERADA')
    def test_removed_tag(self): self.assertEqual(member_state(self.group,self.v,[self.m],[dict(self.w,tags=[])]),'MEMÓRIA ALTERADA')
    def test_workspace(self): self.assertEqual(member_state(self.group,self.v,[self.m],[dict(self.w,workspace={'id':5})]),'DESVINCULADA')
    def test_minimized(self): self.assertEqual(member_state(self.group,self.v,[self.m],[dict(self.w,hidden=True)]),'ESTADO ALTERADO')
    def test_reapply(self):
        data=register_group({'version':1,'groups':[self.group]},dict(self.group,id='a'*32)); self.assertEqual(len(data['groups']),1); self.assertEqual(data['groups'][0]['id'],'a'*32)
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'groups.json'; data={'version':1,'groups':[self.group]}; save_registry(path,data); self.assertEqual(load_registry(path),data)
    def test_bad_registry(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'groups.json'; path.write_text('{"version":2,"groups":[]}'); self.assertRaises(InvalidGeometry,load_registry,path)
    def test_inactive_workspace(self):
        from dataclasses import replace
        self.assertEqual(member_state(self.group,self.v,[replace(self.m,workspace=3)],[self.w]),'WORKSPACE INATIVO')
    def test_changed_bar(self):
        with patch(__name__+'.decoration',return_value=0): self.assertEqual(member_state(self.group,self.v,[self.m],[self.w]),'DECORAÇÃO ALTERADA')


def memory_status(w):
    original_size(w)  # validates all relevant tags and sizes
    tags=snap_tags(w)
    if not tags: return 'SEM TAG'
    _,_,sw,sh=map(int,SNAP.fullmatch(tags[0]).groups())
    cw,ch=size_pair(w['size'])
    return 'ENCAIXE COMPATÍVEL' if abs(cw-sw)<=3 and abs(ch-sh)<=8 else 'TAG RESIDUAL / GEOMETRIA ALTERADA'


class ReapplyTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor()
        self.tag='desktop-v53-snap_838_513_956_1006'
        self.w=mock_window(at=[2,28],size=[956,1006],tags=[self.tag])
        self.stale=dict(self.w,at=[100,100],size=[700,500])
    def test_active_original(self):
        self.assertEqual(make_plan(self.w,self.m,'grid-2x2',1,26)['original'],[838,513])
    def test_stale_original(self):
        self.assertEqual(make_plan(self.stale,self.m,'grid-2x2',1,26)['original'],[700,500])
    def test_active_status(self): self.assertEqual(memory_status(self.w),'ENCAIXE COMPATÍVEL')
    def test_stale_status(self): self.assertIn('RESIDUAL',memory_status(self.stale))
    def test_empty_status(self): self.assertEqual(memory_status(mock_window()),'SEM TAG')
    def test_ready_existing(self):
        with patch(__name__+'.decoration',return_value=26): validate_ready(self.w,self.w,self.m,26)
    def test_ready_changed_tag(self):
        with self.assertRaises(InvalidGeometry): validate_ready(dict(self.w,tags=[]),self.w,self.m,26)
    def test_prepare_mixed(self):
        b=mock_window(address='0x5678',stableId=0x1800004f,at=[200,200])
        with patch(__name__+'.decoration',return_value=26),patch(__name__+'.current_window',side_effect=[self.w,b]),patch(__name__+'.monitor_unchanged'):
            jobs=prepare_batch(self.m,[self.w,b],'two-columns',{1:'0x1234',2:'0x5678'})
        self.assertEqual(jobs[0][1]['original'],[838,513])
        self.assertEqual(jobs[1][1]['original'],[913,574])
    def apply_case(self,w,original):
        p=make_plan(w,self.m,'grid-2x2',1,26)
        placed=dict(w,at=[2,28],size=[956,488]); tagged=dict(placed,tags=[p['proposed_tag']])
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[w,tagged]),patch(__name__+'.wait_rect',return_value=placed),patch(__name__+'.decoration',return_value=26),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
            self.assertEqual(apply_one(w,self.m,p),tagged)
        self.assertEqual(p['original'],original)
        self.assertIn('-'+self.tag,ev.call_args_list[-1].args[0]); self.assertIn('+'+p['proposed_tag'],ev.call_args_list[-1].args[0])
    def test_reapply_active(self): self.apply_case(self.w,[838,513])
    def test_reapply_stale(self): self.apply_case(self.stale,[700,500])
    def test_rollback_preserves_memory(self):
        p=make_plan(self.w,self.m,'grid-2x2',1,26)
        placed=dict(self.w,at=[2,28],size=[956,488],tags=[p['proposed_tag']]); moved=dict(self.w,tags=placed['tags'])
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[placed,self.w]),patch(__name__+'.wait_rect',return_value=moved),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
            rollback_one(self.w,placed,self.m)
        self.assertIn('+'+self.tag,ev.call_args_list[-1].args[0]); self.assertIn('-'+p['proposed_tag'],ev.call_args_list[-1].args[0])
    def test_individual_recovery(self):
        p=make_plan(self.w,self.m,'grid-2x2',1,26)
        placed=dict(self.w,at=[2,28],size=[956,488]); tagged=dict(placed,tags=[p['proposed_tag']])
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[self.w,tagged,placed]),patch(__name__+'.wait_rect',side_effect=[placed,self.w]),patch(__name__+'.decoration',return_value=26),patch(__name__+'.evaluate',side_effect=[None,RuntimeError('falha após tag'),None,None]) as ev,patch('builtins.print'):
            with self.assertRaises(RuntimeError): apply_one(self.w,self.m,p)
        self.assertEqual(ev.call_count,4); self.assertIn('+'+self.tag,ev.call_args_list[2].args[0])
    def test_ambiguous_rejected(self):
        with self.assertRaises(InvalidGeometry): memory_status(dict(self.w,tags=[self.tag,'desktop-v53-snap_1_2_3_4']))
    def test_preencher_rejected(self):
        with self.assertRaises(InvalidGeometry): memory_status(dict(self.w,tags=['desktop-v5-max_0_0_838_513']))


# Activation is deliberately separate from placement/registry commit. No focus hooks.
def focus_order(members, active):
    ordered=sorted(members,key=lambda v:v['slot'])
    if not ordered or len({v['address'] for v in ordered})!=len(ordered):
        raise InvalidGeometry('membros de ativação inválidos')
    try: active_key=identity(active)
    except (ValueError,TypeError,AttributeError): active_key=None
    chosen=next((v for v in ordered if (v['address'],int(v['stable_id'],16))==active_key),ordered[0])
    return [v for v in ordered if v is not chosen]+[chosen]


def activation_code(m,ordered,windows):
    # All guards run before the first mutation. Geometry/tag guards reuse the stable placement API.
    lines=[]
    for v in ordered:
        w=windows[v['address']]
        lines.append('do\n'+guard(w,m,v['titlebar'])+'end\n')
    lines.append("local function checked(d)\n  local r=hl.dispatch(d)\n  assert(type(r)=='table' and r.ok==true, type(r)=='table' and tostring(r.error) or 'dispatch not confirmed')\nend\n")
    for v in ordered:
        selector=lua_quote('address:'+v['address'])
        lines.append(f'checked(hl.dsp.window.alter_zorder({{mode="top",window={selector}}}))\n')
    selector=lua_quote('address:'+ordered[-1]['address'])
    lines.append(f'checked(hl.dsp.focus({{window={selector}}}))\n')
    return ''.join(lines)


def activate_group(m,group):
    monitor_unchanged(m)
    mons,clients=snapshot()
    if m not in mons: raise InvalidGeometry('monitor/workspace alterado antes da ativação')
    members=group['members']; windows={}
    for v in members:
        state=member_state(group,v,mons,clients)
        if state!='CONFIRMADA': raise InvalidGeometry(f'ativação recusada: slot {v["slot"]}: {state}')
        windows[v['address']]=next(w for w in clients if w['address']==v['address'])
    ordered=focus_order(members,query('activewindow'))
    evaluate(activation_code(m,ordered,windows))
    chosen=ordered[-1]
    focused=query('activewindow')
    if identity(focused)!=(chosen['address'],int(chosen['stable_id'],16)):
        raise InvalidGeometry('foco final não confirmado (pode ter mudado por entrada do usuário)')
    print(f'ATIVAÇÃO CONFIRMADA: {len(ordered)} elevações solicitadas | foco no slot {chosen["slot"]} ({chosen["address"]})')


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor(); self.a=mock_window(at=[100,100]); self.b=mock_window(address='0x5678',stableId=0x1800004f,at=[200,200],**{'class':'brave-browser'})
        done=[]
        for i,w in enumerate([self.a,self.b],1):
            p=make_plan(w,self.m,'two-columns',i,26 if i==1 else 0)
            placed=dict(w,at=[p['client']['x'],p['client']['y']],size=[p['client']['w'],p['client']['h']],tags=[p['proposed_tag']]); done.append((w,placed,p))
        self.group=make_group(self.m,done); self.members=self.group['members']; self.windows={x[1]['address']:x[1] for x in done}; self.clients=list(self.windows.values())
    def test_active_member_last(self): self.assertEqual([v['slot'] for v in focus_order(self.members,self.a)],[2,1])
    def test_active_second_last(self): self.assertEqual([v['slot'] for v in focus_order(self.members,self.b)],[1,2])
    def test_outside_focus(self): self.assertEqual(focus_order(self.members,{} )[-1]['slot'],1)
    def test_reused_address_not_preferred(self): self.assertEqual(focus_order(self.members,dict(self.b,stableId=1))[-1]['slot'],1)
    def test_duplicates_rejected(self): self.assertRaises(InvalidGeometry,focus_order,[self.members[0]]*2,{})
    def test_all_raise_once(self):
        code=activation_code(self.m,focus_order(self.members,self.a),self.windows)
        self.assertEqual(code.count('hl.dsp.window.alter_zorder'),2); self.assertEqual(code.count('hl.dsp.focus('),1)
        self.assertIn('checked(hl.dsp.focus({window="address:0x1234"}))',code)
    def test_guards_precede_mutations(self):
        code=activation_code(self.m,focus_order(self.members,self.a),self.windows)
        self.assertLess(code.rindex('decoration changed'),code.index('hl.dsp.window.alter_zorder'))
    def test_four_order(self):
        ms=self.members+[dict(self.members[0],slot=3,address='0x3333',stable_id='3'),dict(self.members[1],slot=4,address='0x4444',stable_id='4')]
        self.assertEqual([v['slot'] for v in focus_order(ms,self.b)],[1,3,4,2])
    def test_valid_activation(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.snapshot',return_value=([self.m],self.clients)),patch(__name__+'.decoration',side_effect=[26,0]),patch(__name__+'.query',side_effect=[self.b,self.b]),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
            activate_group(self.m,self.group); ev.assert_called_once()
    def test_invalid_member_no_dispatch(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.snapshot',return_value=([self.m],self.clients[:1])),patch(__name__+'.decoration',return_value=26),patch(__name__+'.evaluate') as ev:
            self.assertRaises(InvalidGeometry,activate_group,self.m,self.group); ev.assert_not_called()
    def test_focus_unconfirmed(self):
        with patch(__name__+'.monitor_unchanged'),patch(__name__+'.snapshot',return_value=([self.m],self.clients)),patch(__name__+'.decoration',side_effect=[26,0]),patch(__name__+'.query',side_effect=[self.b,self.a]),patch(__name__+'.evaluate'):
            self.assertRaises(InvalidGeometry,activate_group,self.m,self.group)
    def test_whole_old_group_dissolved(self):
        old=dict(self.group,id='old',members=self.members+[dict(self.members[1],address='0x3333',slot=3),dict(self.members[1],address='0x4444',slot=4)])
        self.assertEqual(register_group({'version':1,'groups':[old]},self.group)['groups'],[self.group])



class SignedCoordinateTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor(); self.d=Rect(2,28,956,488)

    def assert_guard(self, code, x, y):
        self.assertIn(f'math.abs(w.at.x - ({x}))<=1',code)
        self.assertIn(f'math.abs(w.at.y - ({y}))<=1',code)
        self.assertNotIn('--',code)

    def test_negative_x(self): self.assert_guard(guard(mock_window(at=[-12,100]),self.m),-12,100)
    def test_negative_y(self): self.assert_guard(guard(mock_window(at=[100,-12]),self.m),100,-12)
    def test_both_negative(self): self.assert_guard(guard(mock_window(at=[-1920,-1080]),self.m),-1920,-1080)
    def test_zero(self): self.assert_guard(guard(mock_window(at=[0,0]),self.m),0,0)
    def test_positive(self): self.assert_guard(guard(mock_window(at=[1920,28]),self.m),1920,28)
    def test_move_negative_source(self): self.assert_guard(move_code(mock_window(at=[-12,-5]),self.m,self.d,26),-12,-5)
    def test_tag_replacement(self):
        w=mock_window(at=[-12,-5],tags=['desktop-v53-snap_913_574_956_488'])
        code=tag_code(w,self.m,'desktop-v53-snap_913_574_956_1006')
        self.assert_guard(code,-12,-5)
        self.assertIn('+desktop-v53-snap_913_574_956_1006',code)
        self.assertIn('-desktop-v53-snap_913_574_956_488',code)
    def test_rollback_negative_destination(self):
        code=move_code(mock_window(at=[2,28]),self.m,Rect(-12,-5,913,574))
        self.assert_guard(code,2,28)
        self.assertIn('x=-12,y=-5,relative=false',code)
    def test_activation_on_negative_monitor(self):
        m=fake_monitor(x=-1920,y=-1080)
        w=mock_window(at=[-1918,-1052],size=[956,1006],tags=['desktop-v53-snap_913_574_956_1006'])
        code=activation_code(m,[{'address':w['address'],'titlebar':26}],{w['address']:w})
        self.assert_guard(code,-1918,-1052)
        self.assertIn('hl.dsp.window.alter_zorder',code)
        self.assertIn('hl.dsp.focus',code)


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.m=fake_monitor()
        self.windows=[
            mock_window(address='0x1234',stableId=1,at=[100,100],size=[956,488]),
            mock_window(address='0x5678',stableId=2,at=[200,200],size=[720,551],**{'class':'org.kde.dolphin'}),
            mock_window(address='0xabcd',stableId=3,at=[300,200],size=[1212,822],**{'class':'com.microsoft.VSCode'}),
            mock_window(address='0xef01',stableId=4,at=[400,200],size=[950,600],**{'class':'brave-browser'}),
        ]
        self.bars=[26,26,0,26]

    def test_exact_classes(self):
        for w in self.windows:
            with self.subTest(cls=w['class']):
                self.assertTrue(supported_class(w))

    def test_excluded_classes(self):
        for cls in ['steam_app_456','Game.EXE','steam_app_123','gamescope','quickshell','steam_proton',
                    'org.kde.plasmashell','xdg-desktop-portal-gtk','brave-browser.exe','',None,[],
                    ' kitty','kitty ','abc\x00def','a'*513]:
            with self.subTest(cls=cls):
                self.assertFalse(supported_class({'class':cls}))

    def test_mixed_layouts(self):
        for key,zones in LAYOUTS.items():
            with self.subTest(layout=key):
                count=len(zones)
                indices=[1,2] if count==2 else list(range(count))
                windows=[self.windows[i] for i in indices]
                bars=[self.bars[i] for i in indices]
                slots={i+1:w['address'] for i,w in enumerate(windows)}
                by_address={w['address']:w for w in windows}
                bar_by_address=dict(zip(by_address,bars))
                with patch(__name__+'.decoration',side_effect=lambda w:bar_by_address[w['address']]),patch(__name__+'.current_window',side_effect=by_address.__getitem__),patch(__name__+'.monitor_unchanged'):
                    jobs=prepare_batch(self.m,windows,key,slots)
                    done=[]
                    for (w,p),bar in zip(jobs,bars):
                        outer=Rect(**p['outer']); client=Rect(**p['client'])
                        self.assertEqual(client,outer.content(bar))
                        self.assertEqual(p['original'],w['size'])
                        final=dict(w,at=[client.x,client.y],size=[client.w,client.h],tags=[p['proposed_tag']])
                        done.append((w,final,p))
                    group=make_group(self.m,done)
                    self.assertEqual([v['class'] for v in group['members']],[w['class'] for w in windows])
                    self.assertEqual([v['titlebar'] for v in group['members']],bars)
                    placed=[f for _,f,_ in done]
                    self.assertTrue(all(member_state(group,v,[self.m],placed)=='CONFIRMADA' for v in group['members']))
                    with tempfile.TemporaryDirectory() as tmp:
                        path=Path(tmp)/'groups.json'
                        data=register_group({'version':1,'groups':[]},group)
                        save_registry(path,data)
                        self.assertEqual(load_registry(path),data)

    def test_new_apps_apply(self):
        for i in (1,2):
            w=self.windows[i]; bar=self.bars[i]
            with self.subTest(cls=w['class']):
                p=make_plan(w,self.m,'two-columns',1,bar)
                c=p['client']
                placed=dict(w,at=[c['x'],c['y']],size=[c['w'],c['h']])
                tagged=dict(placed,tags=[p['proposed_tag']])
                with patch(__name__+'.monitor_unchanged'),patch(__name__+'.current_window',side_effect=[w,tagged]),patch(__name__+'.wait_rect',return_value=placed),patch(__name__+'.decoration',return_value=bar),patch(__name__+'.evaluate') as ev,patch('builtins.print'):
                    self.assertEqual(apply_one(w,self.m,p),tagged)
                    self.assertEqual(ev.call_count,2)
                    self.assertIn(f'reserved_height(w.address)=={bar}',ev.call_args_list[0].args[0])

    def test_new_apps_state_rejections(self):
        for w in self.windows[1:3]:
            for change in [{'floating':False},{'hidden':True},{'mapped':False},{'pinned':True},
                           {'fullscreen':1},{'fullscreenClient':2},{'workspace':{'id':1}},
                           {'monitor':0},{'tags':['desktop-v5-max_0_0_720_551']},
                           {'title':'Picture-in-Picture'}]:
                with self.subTest(cls=w['class'],change=change):
                    self.assertRaises(InvalidGeometry,eligible,dict(w,**change),self.m)

    def test_arbitrary_wayland_apps(self):
        for cls in ['firefox','code','org.kde.kate','org.gnome.Nautilus','org.example.App','com.microsoft.vscode','org.kde.Dolphin','Kitty']:
            with self.subTest(cls=cls):
                w=dict(self.windows[0],**{'class':cls})
                self.assertTrue(supported_class(w)); eligible(w,self.m)
                self.assertEqual(make_plan(w,self.m,'two-columns',1,0)['class'],cls)

    def test_xwayland_excluded(self):
        for flag in [None,0,'false']:
            w=dict(self.windows[0],xwayland=flag)
            with self.subTest(flag=flag):
                self.assertRaises(InvalidGeometry,eligible,w,self.m)
        w=dict(self.windows[0]); del w['xwayland']
        self.assertRaises(InvalidGeometry,eligible,w,self.m)

    def test_pip_title_excluded(self):
        for title in ['Picture-in-Picture','Picture in Picture','Picture_In_Picture','   ','']:
            self.assertRaises(InvalidGeometry,eligible,dict(self.windows[0],title=title),self.m)

    def test_generic_mixed_group(self):
        self.windows[1]=dict(self.windows[1],**{'class':'org.example.Editor'})
        self.windows[2]=dict(self.windows[2],**{'class':'org.example.Browser'})
        self.test_mixed_layouts()

    def test_steam_layout_bounds(self):
        steam=dict(self.windows[0],xwayland=True,initialClass='steam',title='Steam',**{'class':'steam'})
        for reverse in (False, True):
            windows=[steam,self.windows[2]][::(-1 if reverse else 1)]
            jobs=[(w,make_plan(w,self.m,'two-columns',n,0)) for n,w in enumerate(windows,1)]
            props='WM_CLASS(STRING) = "steamwebhelper", "steam"\n_NET_WM_WINDOW_TYPE(ATOM) = _NET_WM_WINDOW_TYPE_NORMAL\nWM_TRANSIENT_FOR:  not found.\nWM_NORMAL_HINTS(WM_SIZE_HINTS):\n  program specified minimum size: 1010 by 600'
            with patch(__name__+'.target_info',side_effect=lambda w:{'xid':17,'min':[200,200],'max':[32768,32768]}),patch('subprocess.check_output',return_value=props):
                adapt_layout(jobs,self.m.usable)
            self.assertEqual([p['outer']['w'] for w,p in jobs],[902,1010] if reverse else [1010,902])
            left,right=[p['outer'] for w,p in jobs]
            self.assertEqual(right['x']-left['x']-left['w'],4)
            with patch(__name__+'.target_info',return_value={'xid':17,'min':[200,200],'max':[32768,32768]}),patch('subprocess.check_output',return_value=props.replace('not found.','window id # 0x1234')):
                self.assertRaises(InvalidGeometry,adapt_layout,jobs,self.m.usable)

    def test_generic_limits_all_layouts(self):
        # Same dimensions must give the same result under unrelated app IDs.
        for layout,slots in LAYOUTS.items():
            jobs=[]
            for i in range(len(slots)):
                w=dict(self.windows[i],**{'class':f'org.example.Window{i}'})
                jobs.append((w,make_plan(w,self.m,layout,i+1,0)))
            with patch(__name__+'.target_info',side_effect=lambda w:{
                'min':[1010,600] if w['class'].endswith('0') else [200,200],'max':[32768,32768]}):
                adapt_layout(jobs,self.m.usable)
            self.assertGreaterEqual(jobs[0][1]['client']['w'],1010)
            self.assertGreaterEqual(jobs[0][1]['client']['h'],600)
    def test_impossible_constraints(self):
        self.assertRaises(InvalidGeometry,distribute,[956,956],[1100,900],[32768,32768])

    def test_class_change(self):
        w=self.windows[2]
        self.assertRaises(InvalidGeometry,check_target,dict(w,**{'class':'com.microsoft.vscode'}),w,self.m)

    def test_unapproved_preflight_no_dispatch(self):
        w=dict(self.windows[2],**{'class':'steam_app_123'})
        with patch(__name__+'.decoration') as bar,patch(__name__+'.evaluate') as ev:
            self.assertRaises(InvalidGeometry,prepare_batch,self.m,[w],'two-columns',{1:w['address']})
            bar.assert_not_called(); ev.assert_not_called()


SLOT_NAMES = {
    'two-columns': ('esquerda', 'direita'),
    'three-columns': ('esquerda', 'centro', 'direita'),
    'main-plus-two': ('principal à esquerda', 'superior direita', 'inferior direita'),
    'grid-2x2': ('superior esquerda', 'superior direita', 'inferior esquerda', 'inferior direita'),
}

def choose(label, items, describe):
    if not items:
        raise InvalidGeometry(f'Sem opções para {label}.')
    print(f'\n{label}')
    for i, item in enumerate(items, 1):
        print(f'  {i}. {describe(item)}')
    while True:
        answer = input('Número (Enter cancela): ').strip()
        if not answer:
            raise KeyboardInterrupt
        if answer.isascii() and answer.isdecimal() and len(answer) <= 8:
            index = int(answer) - 1
            if 0 <= index < len(items):
                return items[index]
        print('Escolha um dos números exibidos.')

def menu_selection(monitors, clients):
    monitor = choose('Monitor', monitors, lambda m: f'{m.name} | workspace {m.workspace}')
    candidates = []
    for w in clients:
        try:
            eligible(w, monitor)
        except InvalidGeometry:
            continue
        candidates.append(w)
    layouts = [key for key, slots in LAYOUTS.items() if len(slots) <= len(candidates)]
    if not layouts:
        raise InvalidGeometry('O menu requer duas janelas elegíveis no workspace ativo desse monitor.')
    layout = choose('Layout', layouts, NAMES.__getitem__)
    slots = {}
    for i, label in enumerate(SLOT_NAMES[layout], 1):
        w = choose(f'Janela {i} | {label}', candidates,
                   lambda row: f"{ascii(row['class'])} | {ascii(row['title'][:80])}")
        candidates.remove(w)
        slots[i] = identity(w)[0]
    return monitor, layout, slots

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--testar',action='store_true'); p.add_argument('--listar',action='store_true'); p.add_argument('--aplicar',action='store_true')
    p.add_argument('--grupos',action='store_true'); p.add_argument('--monitor'); p.add_argument('--layout',choices=LAYOUTS,default='two-columns'); p.add_argument('--slot',action='append',default=[])
    p.add_argument('--menu', action='store_true', help='selecionar monitor, layout e janelas no terminal')
    args=p.parse_args()
    if args.menu and (args.slot or args.monitor or args.grupos or args.listar or args.testar):
        p.error('--menu seleciona monitor, layout e janelas interativamente')
    suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(c) for c in (GeometryTests,WindowTests,ApplyTests,BatchTests,RegistryTests,ReapplyTests,ActivationTests,SignedCoordinateTests,CompatibilityTests)])
    with patch(__name__+'.target_info',side_effect=lambda w:{'min':[1,1],'max':[32768,32768]}):
        result=unittest.TextTestRunner(verbosity=1,stream=sys.stderr).run(suite)
    if not result.wasSuccessful(): raise RuntimeError('testes falharam')
    print(f'{result.testsRun}/{result.testsRun} testes aprovados (simulação).')
    if args.testar: return
    mons,clients=snapshot()
    if args.grupos:
        if args.aplicar or args.listar: p.error('--grupos é somente consulta')
        with registry_lock() as path:
            data=load_registry(path)
            print(f'Registro: {path} | {len(data["groups"])} grupo(s)')
            for g in data['groups']:
                print(f'GRUPO {g["id"]} | {g["layout"]} | {g["monitor"]["name"]}')
                for v in g['members']:
                    print(f'  slot={v["slot"]} {v["address"]} stable={v["stable_id"]} | {member_state(g,v,mons,clients)} | original={v["original"]}')
        return
    if args.listar:
        if args.aplicar: p.error('--listar não pode ser combinado com --aplicar')
        for m in mons:
            print(f'\n{m.name} | workspace={m.workspace}')
            for w in clients:
                try:
                    eligible(w,m)
                    if not supported_class(w): continue
                    print(f"  {identity(w)[0]} | {w['class']} | {w.get('size')} | {memory_status(w)} | original={list(original_size(w))} | {str(w.get('title',''))[:100]!r}")
                except InvalidGeometry as e:
                    if w.get('monitor')==m.id:
                        print(f"  {w.get('address')} | BLOQUEADA: {e}")
        return
    if args.menu:
        try:
            m, args.layout, slots = menu_selection(mons, clients)
        except (KeyboardInterrupt, EOFError):
            print('Seleção cancelada.')
            return
    else:
        if not args.monitor: p.error('--monitor NOME obrigatório')
        matches=[m for m in mons if m.name==args.monitor]
        if len(matches)!=1: raise InvalidGeometry('monitor não encontrado ou ambíguo')
        m=matches[0]; slots=assignments(args.slot,args.layout)
    jobs=prepare_batch(m,clients,args.layout,slots)
    print(json.dumps([plan for _,plan in jobs],ensure_ascii=False,indent=2))
    if not args.aplicar: print('Somente leitura. Use --aplicar explicitamente para mover as janelas.'); return
    if args.menu:
        try:
            if input('Aplicar esta distribuição? [s/N] ').strip().lower() != 's':
                return
        except (KeyboardInterrupt, EOFError):
            return
        refreshed = prepare_batch(m,clients,args.layout,slots)
        if [plan for _, plan in refreshed] != [plan for _, plan in jobs]:
            raise InvalidGeometry('Distribuição mudou durante a confirmação. Abra o menu novamente.')
        jobs = refreshed
    with registry_lock() as path:
        data=load_registry(path)
        done=apply_batch(m,jobs)
        try:
            group=make_group(m,done)
            save_registry(path,register_group(data,group))
        except Exception as exc:
            raise RuntimeError(f'Janelas posicionadas, mas registro NÃO confirmado: {exc}. Arraste para floating antes de repetir.') from exc
        print(f'REGISTRO CONFIRMADO: {group["id"]} | {path}')
        try:
            activate_group(m,group)
        except Exception as exc:
            raise RuntimeError(f'Layout aplicado e registrado; elevação/foco não confirmados: {exc}. Geometria e registro preservados.') from exc

if __name__=='__main__':
    try:
        if sys.argv[1:2] == ["--load-resize-sync"]:
            if len(sys.argv) != 4:
                raise ResizeSyncError("Expected a Resize Sync path and Hyprland commit.")
            load_resize_sync(sys.argv[2], sys.argv[3])
            sys.exit(0)
        main()
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as e:
        print(f'ERRO: {e}',file=sys.stderr); sys.exit(1)
