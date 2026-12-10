#!/usr/bin/env python3
"""Instala o menu de janelas e o splash da sessão Hyprland."""
import argparse
from datetime import datetime
from pathlib import Path
import fcntl
import json
import os
import re
import runpy
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
DATA = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
BASE = DATA / "hyprland-rebuild"
INSTALL = BASE / "window-control"
LAUNCHER = DATA / "applications/hyprland-window-control.desktop"
MENU = "menu-layouts-quickshell.py"
ENGINE = "snap-layout-apply.py"
BEGIN = "-- INICIO splash de sessao (gerenciado)"
END = "-- FIM splash de sessao (gerenciado)"
MARKER = b"X-Hyprland-Window-Control=managed\n"
RESIZE_HOOK = " -- Window Control Resize Sync"


def write_atomic(path, data, mode):
    if data is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def desktop_argument(path):
    value = str(path)
    if "\n" in value or "\r" in value:
        raise ValueError("O caminho de instalação deve caber em uma linha.")
    value = re.sub(r'([\\"$`])', r'\\\1', value).replace("%", "%%")
    return '"' + value.replace("\\", "\\\\") + '"'


def repair_resize_sync(engine_source, override):
    api = runpy.run_path(str(engine_source))
    if "load_resize_sync" not in api:
        return ""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        print("Abra o instalador em uma sessão Hyprland para verificar o Resize Sync.")
        return None
    try:
        active = api["resize_sync_version"]()
        if active and active != api["RESIZE_SYNC_VERSION"]:
            api["require_resize_sync"]()
            print(f"Resize Sync {active} já está ativo.")
            return None
        version, commit = api["resize_sync_session"]()
        if version != api["RESIZE_SYNC_HYPRLAND"]:
            if active:
                api["require_resize_sync"]()
                print(f"Resize Sync {active} já está ativo.")
            else:
                print(f"Resize Sync não está ativo. A compilação incluída no fluxo anterior era para Hyprland "
                      f'{api["RESIZE_SYNC_HYPRLAND"]}; a sessão atual usa {version}.')
            return None
        plugin = api["RESIZE_SYNC_NAME"] + ".so"
        if override:
            binary = override.resolve(strict=True)
        else:
            build_root = Path.home() / ".local/share/hyprland-rebuild"
            candidates = sorted(build_root.glob("snap-layout-resize-sync-v055164-*/" + plugin))
            candidates = [p for p in candidates if p.is_file() and not p.is_symlink()
                          and not p.parent.is_symlink() and p.stat().st_uid == os.getuid()]
            if len(candidates) != 1:
                if active:
                    api["require_resize_sync"]()
                    print(f"Resize Sync {active} já está ativo.")
                if candidates:
                    print("Há mais de uma compilação local. Para configurar o autoload, use "
                          "--resize-sync com o caminho da compilação que você usa.")
                elif not active:
                    print("Resize Sync não está ativo e a compilação local v0.5.5.1.6.4 não foi encontrada.")
                return None
            binary = candidates[0].resolve()
        if binary.name != plugin or not binary.is_file() or binary.stat().st_uid != os.getuid():
            raise ValueError("Use o arquivo local snap-layout-resize-sync.so.")
        api["load_resize_sync"](binary, commit)
        print(f'Resize Sync {api["RESIZE_SYNC_VERSION"]} confirmado nesta sessão.')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
        print(f"Resize Sync: {err}", file=sys.stderr)
        return None
    command = shlex.join(["/usr/bin/python3", str(INSTALL / ENGINE), "--load-resize-sync",
                          str(binary), commit])
    return f'hl.on("hyprland.start", function() hl.exec_cmd({json.dumps(command, ensure_ascii=False)}) end)' + RESIZE_HOOK


def configuration(source, *, remove, splash, resize_hook=None):
    pattern = rf"\n{re.escape(BEGIN)}\n.*?\n{re.escape(END)}\n"
    managed = re.search(pattern, source, flags=re.S)
    clean, count = re.subn(pattern, "", source, flags=re.S)
    if count > 1 or BEGIN in clean or END in clean:
        raise ValueError("O bloco gerenciado do splash está duplicado ou incompleto.")
    if remove:
        return clean
    lua = [
        'hl.window_rule({name="window-control-steam-min", '
        'match={class="^steam$",title="^Steam$",xwayland=true}, min_size="480 300"})'
    ]
    if splash:
        command = shlex.join(["/usr/bin/python3", str(INSTALL / MENU), "--splash"])
        lua.append(f'hl.on("hyprland.start", function() hl.exec_cmd({json.dumps(command, ensure_ascii=False)}) end)')
    if resize_hook is None and managed:
        resize_hook = next((line for line in managed[0].splitlines() if line.endswith(RESIZE_HOOK)), None)
    if resize_hook:
        lua.append(resize_hook)
    body = "\n".join(lua)
    return f"{clean}\n{BEGIN}\n{body}\n{END}\n"


def configure(args):
    config = (CONFIG / "hypr/hyprland.lua").resolve(strict=True)
    backup = BASE / "backups" / datetime.now().strftime("window-control-%Y%m%d-%H%M%S-%f")
    fd = os.open(config.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        original = config.read_bytes()
        source_config = original.decode()
        # Validate the managed block before attempting session repair.
        configuration(source_config, remove=args.desfazer, splash=not args.sem_splash)
        resize_hook = None
        launcher = LAUNCHER.read_bytes() if LAUNCHER.exists() else None
        if launcher is not None and MARKER not in launcher.splitlines(keepends=True):
            raise ValueError(f"Já existe um lançador não gerenciado em {LAUNCHER}.")

        files = {}
        if args.desfazer:
            files[LAUNCHER] = (None, 0o644)
        else:
            if not (shutil.which("qs") or shutil.which("quickshell")):
                raise ValueError("Quickshell não está disponível no PATH.")
            folder = Path(__file__).resolve().parent
            for name in (MENU, ENGINE):
                source = args.motor if name == ENGINE and args.motor else folder / name
                payload = source.read_bytes()
                compile(payload, str(source), "exec")
                files[INSTALL / name] = (payload, 0o644)
            resize_hook = repair_resize_sync(args.motor or folder / ENGINE, args.resize_sync)
            entry = (
                "[Desktop Entry]\nType=Application\nName=Window Control\n"
                "Comment=Apply and restore window layouts in Hyprland\n"
                f"Exec=/usr/bin/python3 {desktop_argument(INSTALL / MENU)}\n"
                "Icon=preferences-system-windows\nTerminal=false\nCategories=Utility;\n"
            ).encode() + MARKER
            files[LAUNCHER] = (entry, 0o644)
        updated = configuration(source_config, remove=args.desfazer, splash=not args.sem_splash,
                                resize_hook=resize_hook).encode()
        files[config] = (updated, stat.S_IMODE(config.stat().st_mode))

        previous = {}
        for path, (payload, mode) in files.items():
            old = path.read_bytes() if path.exists() else None
            old_mode = stat.S_IMODE(path.stat().st_mode) if old is not None else mode
            if payload != old:
                previous[path] = (old, old_mode)
        if not previous:
            print("O estado solicitado já está instalado.")
            return
        for path, (old, _) in previous.items():
            if old is not None:
                write_atomic(backup / ("hyprland.lua" if path == config else path.name), old, 0o600)
        completed = []
        try:
            for path in previous:
                if path == config and config.read_bytes() != original:
                    raise ValueError("O hyprland.lua mudou durante a instalação. Execute novamente.")
                write_atomic(path, *files[path])
                completed.append(path)
        except (ValueError, OSError):
            for path in reversed(completed):
                write_atomic(path, *previous[path])
            raise
    finally:
        os.close(fd)
    if backup.exists():
        print("Backup em", backup)
    if args.desfazer:
        print("Lançador removido e splash desativado. Os presets foram preservados.")
    else:
        print("Menu instalado. Procure por Window Control no lançador de aplicativos.")
        if not args.sem_splash:
            print("O splash aparecerá no próximo login no Hyprland.")
            print("Teste manual:", shlex.join(["/usr/bin/python3", str(INSTALL / MENU), "--splash"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--desfazer", action="store_true", help="remove o lançador e desativa o splash")
    modes.add_argument("--sem-splash", action="store_true", help="instala apenas o menu")
    parser.add_argument("--resize-sync", type=Path, help="caminho da compilação local do Resize Sync")
    parser.add_argument("--motor", type=Path, help="usa um snap-layout-apply.py local em vez do incluído")
    try:
        configure(parser.parse_args())
    except (OSError, ValueError, SyntaxError) as exc:
        sys.exit(f"Erro: {exc}")
