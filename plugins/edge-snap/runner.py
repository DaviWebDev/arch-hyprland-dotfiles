#!/usr/bin/env python3
"""Apply existing desktop helper only after a validated native move ends."""
import json, os, re, subprocess, sys, time, math
from pathlib import Path
BASE = Path(__file__).resolve().parent
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME", ""))
if not CONFIG_HOME.is_absolute():
    CONFIG_HOME = Path.home() / ".config"
HELPER = CONFIG_HOME / "hypr/custom/scripts/windows-desktop.py"
EDGE = 8

def log(msg):
    with (BASE/'actions.log').open('a', encoding='utf-8') as f:
        print(f'{time.monotonic():.3f} {msg}', file=f)

def query(name):
    return json.loads(subprocess.check_output(['/usr/bin/hyprctl','-j',name], text=True, timeout=5))

def rect(m):
    if m.get('disabled') or m.get('mirrorOf') not in (None, '', 'none'):
        return None
    x,y = float(m['x']),float(m['y'])
    w,h = float(m['width']),float(m['height'])
    if int(m.get('transform',0)) in (1,3,5,7): w,h=h,w
    s=float(m.get('scale',1))
    if not math.isfinite(s) or s<=0: return None
    return (m['id'], x,y,w/s,h/s)

def zone(monitors,cx,cy):
    rs=[r for m in monitors if (r:=rect(m)) is not None]
    hits=[r for r in rs if r[1]<=cx<r[1]+r[3] and r[2]<=cy<r[2]+r[4]]
    if len(hits)!=1: return None
    mid,x,y,w,h=hits[0]
    left,right,top=cx-x<=EDGE,x+w-1-cx<=EDGE,cy-y<=EDGE
    for oid,ox,oy,ow,oh in rs:
        if oid==mid: continue
        if oy<=cy<oy+oh:
            if abs(ox+ow-x)<=2: left=False
            if abs(x+w-ox)<=2: right=False
        if ox<=cx<ox+ow and abs(oy+oh-y)<=2: top=False
    action='maximizar' if top else 'encaixar-esquerda' if left else 'encaixar-direita' if right else None
    return (mid,action) if action else None

def eligible(w, stable):
    if not w or not w.get('mapped') or not w.get('floating') or w.get('hidden') or w.get('pinned'): return False
    v=w.get('stableId',w.get('stableID'))
    if v is None or (int(v,16) if isinstance(v,str) else int(v))!=int(stable,16): return False
    ws=w.get('workspace') or {}
    if not isinstance(ws.get('id'),int) or ws['id']<=0 or str(ws.get('name','')).startswith('special:'): return False
    if max(int(w.get('fullscreen',0)),int(w.get('fullscreenClient',0)))>=2: return False
    cls=str(w.get('class','')).lower(); title=str(w.get('title','')).lower()
    if not cls or not title or cls in ('gamescope','steam_proton') or cls.startswith('steam_app_') or cls.endswith('.exe') or 'quickshell' in cls or re.search(r'picture.in.picture',title): return False
    return True

def invoke(a,action):
    start=time.monotonic()
    r=subprocess.run(['/usr/bin/python3',str(HELPER),'acao',action,a],text=True,capture_output=True,timeout=15)
    log(f'{a}: action={action} exit={r.returncode} elapsed_ms={(time.monotonic()-start)*1000:.1f} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()!r}')
    return r.returncode

SNAP_PREFIX = 'desktop-v53-snap_'
SNAP_RE = re.compile(r'desktop-v53-snap_(\d+)_(\d+)_(\d+)_(\d+)')
MAX_RE = re.compile(r'desktop-v5-max_-?\d+_-?\d+_(\d+)_(\d+)')

def dimensions(value):
    if not isinstance(value, (tuple,list)) or len(value)!=2: return None
    if any(not isinstance(n,(int,float)) or isinstance(n,bool) or not math.isfinite(n) or n<1 or n>65535 or int(n)!=n for n in value): return None
    return tuple(map(int,value))

# Logical pixels. This is a bounded heuristic, not a resize-event detector.
# Width uses the existing lateral geometry tolerance; height allows the
# eight-pixel discrepancy actually recorded during Steam's restore.
def matches_snap(base, snapped):
    return abs(base[0]-snapped[0])<=3 and abs(base[1]-snapped[1])<=8

def original_size(w):
    """Remember content dimensions before lateral snap, not after resizing."""
    tags=[str(t) for t in w.get('tags',[])]
    max_tags=[t for t in tags if t.startswith('desktop-v5-max_')]
    if max_tags:
        if len(max_tags)!=1 or not (m:=MAX_RE.fullmatch(max_tags[0])): return None
        base=dimensions(tuple(map(int,m.groups())))
    else:
        base=dimensions(w.get('size'))
    if base is None: return None
    saved=[t for t in tags if t.startswith(SNAP_PREFIX)]
    if len(saved)==1 and (m:=SNAP_RE.fullmatch(saved[0])):
        ow,oh,sw,sh=map(int,m.groups())
        # The custom maximizer / CSD may normalize the restored content box
        # by a few pixels (observed Steam: 956x1032 -> 956x1024).
        # Keep the original across this bounded discrepancy, not arbitrary
        # manual resizes or an entire maximized rectangle.
        if dimensions((ow,oh)) and dimensions((sw,sh)) and matches_snap(base,(sw,sh)):
            return (ow,oh)
    return base

def remember_snap(a,stable,mon,action,before_size):
    if before_size is None:
        log(f'{a}: restore geometry unavailable; snap unchanged'); return
    w=next((w for w in query('clients') if w.get('address')==a),None)
    if not eligible(w,stable) or w.get('monitor')!=mon['id'] or int(w.get('fullscreen',0))!=0 or int(w.get('fullscreenClient',0))!=0 or any(str(t).startswith('desktop-v5-max_') for t in w.get('tags',[])):
        log(f'{a}: restore geometry not saved; postcondition failed'); return
    size=dimensions(w.get('size'))
    pos=w.get('at')
    if not size or not isinstance(pos,list) or len(pos)!=2:
        log(f'{a}: restore geometry not saved; invalid rectangle'); return
    # Validate the lateral destination; skip unexpected geometries rather than
    # remembering a failed snap or a window that moved during the helper call.
    r=rect(mon)
    if not r: return
    _,mx,my,mw,mh=r
    left,top,right,bottom=map(int,mon.get('reserved',[0,0,0,0]))
    aw=int(mw)-left-right; ah=int(mh)-top-bottom
    half=aw//2; x=int(mx)+left+2
    if action=='encaixar-direita': x+=half; half=aw-half
    elif action!='encaixar-esquerda': return
    expected_w=half-4
    if abs(pos[0]-x)>3 or abs(size[0]-expected_w)>3 or abs(pos[1]+size[1]-(int(my)+top+ah-2))>4:
        log(f'{a}: restore geometry not saved; unexpected/constrained lateral rectangle at={pos} size={size}'); return
    tag=SNAP_PREFIX+'_'.join(map(str,(*before_size,*size)))
    code=f"""local id={json.dumps('address:'+a)}
local w=hl.get_window(id)
assert(w and w.floating and not w.pinned and w.fullscreen==0 and w.fullscreen_client==0, 'target changed')
assert(math.abs(w.size.x-{size[0]})<=1 and math.abs(w.size.y-{size[1]})<=1, 'size changed')
assert(math.abs(w.at.x-{int(pos[0])})<=1 and math.abs(w.at.y-{int(pos[1])})<=1, 'position changed')
local previous={{}}
for _,t in ipairs(w.tags or {{}}) do
    if t:sub(1,#'desktop-v53-snap_')=='desktop-v53-snap_' then previous[#previous+1]=t end
    assert(t:sub(1,#'desktop-v5-max_')~='desktop-v5-max_', 'target maximized')
end
for _,t in ipairs(previous) do hl.dispatch(hl.dsp.window.tag({{window=id,tag='-'..t}})) end
hl.dispatch(hl.dsp.window.tag({{window=id,tag='+'..{json.dumps(tag)}}}))
"""
    result=subprocess.run(['/usr/bin/hyprctl','eval',code],text=True,capture_output=True,timeout=5)
    if result.returncode or result.stdout.strip().lower()!='ok':
        log(f'{a}: restore geometry tagging failed: {result.stdout.strip()!r} {result.stderr.strip()!r}'); return
    current=next((w for w in query('clients') if w.get('address')==a),None)
    if not eligible(current,stable) or tag not in current.get('tags',[]):
        log(f'{a}: restore geometry tag not confirmed'); return
    log(f'{a}: RESTORE-SAVED stable={stable} original={before_size} snapped={size} tag={tag}')

def lateral_with_memory(a,stable,mon,action,w,apply):
    # The validated v0.5.2.4 operation remains unchanged. Memory is supplemental.
    before=original_size(w)
    log(f'{a}: MEMORY-SOURCE stable={stable} size={w.get("size")} original={before} tags={[t for t in w.get("tags",[]) if str(t).startswith((SNAP_PREFIX,"desktop-v5-max_"))]}')
    result=apply()
    if result==0:
        try: remember_snap(a,stable,mon,action,before)
        except Exception as e: log(f'{a}: restore geometry recording failed: {e}')
    return result

def direct_lateral(a, stable, tag, mon, action):
    # Same usable area and margins as windows-desktop.py::snap().
    # Only custom maximization with internal=0 is eligible here.
    scale=float(mon.get('scale',1)); width=float(mon['width']); height=float(mon['height'])
    if int(mon.get('transform',0)) in (1,3,5,7): width,height=height,width
    left,top,right,bottom=map(int,mon.get('reserved',[0,0,0,0]))
    available_w=int(width/scale)-left-right
    available_h=int(height/scale)-top-bottom
    outer_w=available_w//2; outer_x=int(mon['x'])+left
    if action=='encaixar-direita': outer_x+=outer_w; outer_w=available_w-outer_w
    elif action!='encaixar-esquerda': raise RuntimeError('invalid lateral action')
    x=outer_x+2; y=int(mon['y'])+top+2; half=outer_w-4; height=available_h-4
    if half<200 or height<200: raise RuntimeError('insufficient usable area')
    name=str(mon['name'])
    if not re.fullmatch(r'[A-Za-z0-9_.:-]+',name): raise RuntimeError('unsupported monitor name')
    # One eval in the compositor thread: validate first; never call fake_max
    # or apply the saved normal rectangle as an intermediate geometry.
    code = f"""local id={json.dumps('address:'+a)}
local tag={json.dumps(tag)}
local w=hl.get_window(id)
assert(w and w.floating and not w.pinned and w.monitor and w.monitor.name=={json.dumps(name)}, 'target changed')
assert(w.fullscreen==0 and (w.fullscreen_client==0 or w.fullscreen_client==1), 'unsupported state')
local n=0; local found=false
for _,t in ipairs(w.tags or {{}}) do
    if t:sub(1,#'desktop-v5-max_')=='desktop-v5-max_' then n=n+1; found=found or t==tag end
end
assert(n==1 and found, 'restore tag changed')
local bar=hl.plugin.hyprbars.reserved_height(w.address)
assert(type(bar)=='number' and bar>=0 and bar==math.floor(bar) and {height}-bar>=200, 'invalid decoration reservation')
if w.fullscreen_client==1 then
    hl.dispatch(hl.dsp.window.fullscreen_state({{window=id,internal=0,client=0,action='set',layout_aware=false}}))
end
hl.dispatch(hl.dsp.window.resize({{window=id,x={half},y={height}-bar,relative=false}}))
hl.dispatch(hl.dsp.window.move({{window=id,x={x},y={y}+bar,relative=false}}))
hl.dispatch(hl.dsp.window.tag({{window=id,tag='-'..tag}}))
"""
    start=time.monotonic()
    r=subprocess.run(['/usr/bin/hyprctl','eval',code],text=True,capture_output=True,timeout=5)
    log(f'{a}: direct lateral {action} source_tag={tag} exit={r.returncode} elapsed_ms={(time.monotonic()-start)*1000:.1f} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()!r}')
    if r.returncode or r.stdout.strip().lower()!='ok':
        log(f'{a}: direct lateral not confirmed; no automatic retry'); return 1
    w=next((w for w in query('clients') if w.get('address')==a),None)
    if not eligible(w,stable) or w.get('monitor')!=mon['id'] or int(w.get('fullscreen',0))!=0 or int(w.get('fullscreenClient',0))!=0 or any(str(t).startswith('desktop-v5-max_') for t in w.get('tags',[])):
        log(f'{a}: direct lateral postcondition failed; no automatic retry'); return 1
    log(f'{a}: direct lateral confirmed at={w.get("at")} size={w.get("size")}')
    return 0

def main():
    if len(sys.argv)!=5: raise RuntimeError('expected address, stable ID, cursor x/y')
    a,stable,x,y=sys.argv[1:]
    if not re.fullmatch(r'0x[0-9a-f]+',a) or not re.fullmatch(r'[0-9a-f]+',stable): raise RuntimeError('invalid identity')
    x,y=float(x),float(y)
    if not math.isfinite(x) or not math.isfinite(y): raise RuntimeError('invalid cursor')
    monitors=query('monitors')
    hit=zone(monitors,x,y)
    if hit is None:
        log(f'{a}: no zone ({x},{y})'); return
    mid,action=hit
    w=next((w for w in query('clients') if w.get('address')==a),None)
    if not eligible(w,stable):
        log(f'{a}: target no longer eligible'); return
    if w.get('monitor')!=mid:
        log(f'{a}: monitor mismatch window={w.get("monitor")} cursor={mid}'); return
    if not HELPER.is_file(): raise RuntimeError('existing helper missing')
    internal,client=int(w.get('fullscreen',0)),int(w.get('fullscreenClient',0))
    tags=[str(t) for t in w.get('tags',[]) if str(t).startswith('desktop-v5-max_')]
    # Only normalize an unambiguous custom Preencher state. Never normalize
    # native fullscreen or an untagged native/client maximization here.
    if internal!=0 or client not in (0,1):
        log(f'{a}: native or unsupported state {internal}/{client}; skipped'); return
    if tags:
        if len(tags)!=1 or not re.fullmatch(r'desktop-v5-max_-?\d+_-?\d+_\d+_\d+',tags[0]):
            log(f'{a}: ambiguous restore tag; skipped'); return
        if action in ('encaixar-esquerda','encaixar-direita'):
            mon=next((m for m in monitors if m['id']==mid),None)
            if mon is None: raise RuntimeError('monitor disappeared')
            return lateral_with_memory(a,stable,mon,action,w,lambda: direct_lateral(a,stable,tags[0],mon,action))
        # Existing helper owns restore geometry and tag cleanup.
        # Revalidate identity and the target state before the next action.
        log(f'{a}: tagged Preencher; restoring before {action} class={w.get("class")}')
        if invoke(a,'alternar-max'):
            log(f'{a}: restore failed; snap cancelled'); return 1
        w=next((w for w in query('clients') if w.get('address')==a),None)
        if not eligible(w,stable) or w.get('monitor')!=mid:
            log(f'{a}: target or monitor changed after restore; snap cancelled'); return
        if int(w.get('fullscreen',0))!=0 or int(w.get('fullscreenClient',0))!=0 or any(str(t).startswith('desktop-v5-max_') for t in w.get('tags',[])):
            log(f'{a}: restore not confirmed; snap cancelled'); return
        log(f'{a}: restore confirmed')
    elif client!=0:
        log(f'{a}: untagged client maximize; skipped'); return
    log(f'{a}: {action} monitor={mid} cursor={x},{y} class={w.get("class")}')
    if action in ('encaixar-esquerda','encaixar-direita'):
        mon=next((m for m in monitors if m['id']==mid),None)
        if mon is None: return 1
        return lateral_with_memory(a,stable,mon,action,w,lambda: invoke(a,action))
    return invoke(a,action)

if __name__=='__main__':
    try: sys.exit(main() or 0)
    except Exception as e:
        log(f'ERROR: {e}'); sys.exit(1)
