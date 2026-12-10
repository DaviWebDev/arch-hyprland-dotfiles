#!/usr/bin/env python3
"""Validate live target and invoke existing helper, outside the compositor."""
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME", ""))
if not CONFIG_HOME.is_absolute():
    CONFIG_HOME = Path.home() / ".config"
HELPER = CONFIG_HOME / "hypr/custom/scripts/windows-desktop.py"

def eligible(w, classes):
    return bool(w and w.get('class') in classes and w.get('title') and w.get('xwayland') and w.get('mapped'))

def log(message):
    with (BASE / 'actions.log').open('a', encoding='utf-8') as out:
        print(f'{time.monotonic():.3f} {message}', file=out, flush=True)

def main():
    if len(sys.argv) != 4:
        raise RuntimeError('expected address, stable ID and action')
    address, stable, action = sys.argv[1:]
    if action not in {"minimize", "maximize", "restore", "toggle"}:
        raise RuntimeError("invalid action")
    if not re.fullmatch(r'0x[0-9a-f]+', address) or not re.fullmatch(r'[0-9a-f]+', stable):
        raise RuntimeError('invalid window identity')
    # Serialize concurrent requests for the same target; no fixed debounce timer.
    with (BASE / ('target-' + address + '.lock')).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log(f'{address}: request already in progress')
            return
        clients = json.loads(subprocess.check_output(['/usr/bin/hyprctl', '-j', 'clients'], text=True, timeout=5))
        w = next((w for w in clients if w.get('address') == address), None)
        classes = json.loads((BASE / 'classes.json').read_text(encoding='utf-8'))
        if not eligible(w, classes):
            log(f'{address}: target no longer matches; skipped')
            return
        value = w.get('stableId', w.get('stableID'))
        if value is None or (int(value, 16) if isinstance(value, str) else int(value)) != int(stable, 16):
            log(f'{address}: stable ID mismatch or absent ({value!r}); skipped')
            return
        ws = w.get('workspace') or {}
        if any(str(ws.get(k, '')).lower().startswith('special') for k in ('name', 'address', 'type')) or w.get('hidden'):
            log(f'{address}: already hidden or special workspace; skipped')
            return
        if not HELPER.is_file():
            raise RuntimeError('existing helper not found')
        internal, client = int(w.get('fullscreen', 0)), int(w.get('fullscreenClient', 0))
        maxed = internal == 1 or client == 1 or any(
            re.fullmatch(r'desktop-v5-max_-?\d+_-?\d+_\d+_\d+', t)
            for t in w.get('tags', []) if isinstance(t, str))
        if action != 'minimize' and (internal >= 2 or client >= 2):
            log(f'{address}: real fullscreen; request ignored')
            return
        if action == 'minimize':
            helper_action = 'minimizar'
        elif action == 'maximize':
            if maxed:
                log(f'{address}: already maximized (ADD)'); return
            helper_action = 'maximizar'
        elif action == 'restore':
            if not maxed:
                log(f'{address}: already restored (REMOVE)'); return
            helper_action = 'alternar-max'
        else:
            helper_action = 'alternar-max'
        log(f'{address}: invoking {helper_action} ({action})')
        # Never use a shell to invoke the user's existing helper.
        started = time.monotonic()
        result = subprocess.run(['/usr/bin/python3', str(HELPER), 'acao', helper_action, address], text=True, capture_output=True, timeout=30)
        log(f'{address}: helper exit={result.returncode} elapsed_ms={(time.monotonic()-started)*1000:.1f} stdout={result.stdout.strip()!r} stderr={result.stderr.strip()!r}')
        if result.returncode:
            sys.exit(result.returncode)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        log(f'ERROR: {exc}')
        sys.exit(1)
