#!/usr/bin/env python3
"""Instala ou remove o carregamento dos plugins locais na inicialização do Hyprland."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile

HOME = Path.home()


def xdg_home(name, default):
    path = Path(os.environ.get(name, ""))
    return path if path.is_absolute() else HOME / default


CONFIG = xdg_home("XDG_CONFIG_HOME", ".config") / "hypr/hyprland.lua"
BASE = xdg_home("XDG_DATA_HOME", ".local/share") / "hyprland-rebuild"
HELPER = BASE / "autoload/iniciar.py"
LOG = BASE / "autoload/inicio.log"
PLUGINS = {
    "edge-snap": ("0.5.4.3", BASE / "plugins/edge-snap/edge-snap.so"),
    "csd-state-bridge": ("0.5.1.1", BASE / "plugins/csd-state-bridge/csd-state-bridge.so"),
}
BEGIN = "-- INICIO plugins locais de janelas (gerenciado)"
END = "-- FIM plugins locais de janelas (gerenciado)"


def ctl(*args):
    p = subprocess.run(["hyprctl", *args], capture_output=True, text=True, timeout=12)
    if p.returncode:
        raise ValueError((p.stderr or p.stdout).strip() or "Falha em hyprctl")
    return p.stdout.strip()


def commit():
    info = json.loads(ctl("-j", "version"))
    value = info.get("commit") or info.get("hash")
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{7,64}", value):
        raise ValueError("Não consegui identificar o commit do Hyprland.")
    return value


def versions():
    result = {}
    for name, version in re.findall(r"^Plugin (\S+) by [^\n]*:\s*Handle:[^\n]*\s+Version:\s*([^\s]+)", ctl("plugin", "list"), re.M):
        result[name] = version
    return result


def write_atomic(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_bytes(data)
        tmp.chmod(mode)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def autoload(expected):
    with LOG.open("a", encoding="utf-8") as log:
        try:
            if commit() != expected:
                raise ValueError("Hyprland mudou de build. Revalide os plugins antes de atualizar o autoload.")
            active = versions()
            for name, (version, path) in PLUGINS.items():
                if name not in active:
                    answer = ctl("plugin", "load", str(path))
                    active = versions()
                    if active.get(name) != version:
                        raise ValueError(f"{name}: {answer}; carregamento não confirmado")
                elif active[name] != version:
                    raise ValueError(f"{name}: versão ativa diferente da validada")
            msg = "Dois plugins ativos nas versões esperadas."
        except (OSError, ValueError, subprocess.SubprocessError) as err:
            print(datetime.now().isoformat(), err, file=log)
            raise
        print(datetime.now().isoformat(), msg, file=log)


def configure(remove):
    cfg = CONFIG.resolve(strict=True)
    with directory_lock(cfg.parent):
        original = cfg.read_bytes()
        source = original.decode()
        # O bloco começa com uma quebra adicional para permitir remoção byte a byte.
        pattern = r"\n" + re.escape(BEGIN) + r"\n[^\n]*\n" + re.escape(END) + r"\n"
        clean, count = re.subn(pattern, "", source)
        if count > 1 or BEGIN in clean or END in clean:
            raise ValueError("Bloco gerenciado ambíguo. Configuração preservada.")
        if remove:
            updated = clean
        else:
            active = versions()
            for name, (version, path) in PLUGINS.items():
                if not path.is_file() or active.get(name) != version:
                    raise ValueError(f"Valide {name} {version} na sessão antes de instalar: {path}")
            command = shlex.join(["/usr/bin/python3", str(HELPER), "--iniciar", commit()])
            block = 'hl.on("hyprland.start", function() hl.exec_cmd(' + json.dumps(command, ensure_ascii=False) + ') end)'
            updated = clean + "\n" + BEGIN + "\n" + block + "\n" + END + "\n"
            write_atomic(HELPER, Path(__file__).read_bytes(), 0o700)
        if updated == source:
            print("Configuração já corresponde ao solicitado.")
            return
        backup = BASE / "backups" / datetime.now().strftime("autoload-%Y%m%d-%H%M%S-%f") / "hyprland.lua"
        write_atomic(backup, original, 0o600)
        if cfg.read_bytes() != original:
            raise ValueError("A configuração mudou durante a instalação. Repita.")
        write_atomic(cfg, updated.encode(), cfg.stat().st_mode & 0o777)
        print("Autoload removido." if remove else "Autoload instalado para a próxima sessão.")
        print("Backup:", backup)




@contextmanager
def directory_lock(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--desfazer", action="store_true")
    modes.add_argument("--iniciar", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        if args.iniciar:
            autoload(args.iniciar)
        else:
            configure(args.desfazer)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f"Erro: {exc}")
