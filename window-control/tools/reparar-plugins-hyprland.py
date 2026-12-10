#!/usr/bin/env python3
"""Recompila e reinstala os quatro plugins afetados na instalação Hyprland 0.57.2."""

import argparse
import fcntl
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile


HYPRLAND_COMMIT = "11cbc6c577b84ffb1edf4df3fc5b6128c3ae6947"
PLUGINS = (
    "edge-snap/edge-snap.so",
    "csd-state-bridge/csd-state-bridge.so",
    "snap-layout-resize-sync/snap-layout-resize-sync.so",
    "omarchy-titlebars/titlebars.so",
)
HELPERS = ("edge-snap/runner.py", "csd-state-bridge/runner.py", "csd-state-bridge/classes.json")
ABI_COMPONENTS = (
    ("aq", "AQUAMARINE_VERSION"),
    ("hu", "HYPRUTILS_VERSION"),
    ("hg", "HYPRGRAPHICS_VERSION"),
    ("hc", "HYPRCURSOR_VERSION"),
    ("hlg", "HYPRLANG_VERSION"),
)


def require_offline():
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            ours = process.stat().st_uid == os.getuid()
            if ours and (process / "comm").read_text(errors="replace").strip().lower() == "hyprland":
                raise ValueError("Encerre a sessão Hyprland e rode pelo KDE ou por um TTY.")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue


def installed_abi():
    binary = shutil.which("Hyprland") or shutil.which("hyprland")
    if binary is None:
        raise FileNotFoundError("Executável Hyprland ausente no PATH.")
    version = subprocess.check_output([binary, "--version"], text=True, timeout=15)
    match = re.search(r"^Version ABI string:\s*(\S+)", version, re.MULTILINE)
    if not match or not match[1].startswith(HYPRLAND_COMMIT + "_"):
        raise ValueError(f"A build instalada difere da versão validada pelo projeto. Saída de versão:\n{version}")
    return match[1]


def header_abi():
    flags = subprocess.check_output(["pkg-config", "--cflags", "hyprland"], text=True, timeout=15)
    macros = subprocess.check_output(["c++", *shlex.split(flags), "-dM", "-E", "-x", "c++", "-"],
                                     input="#include <hyprland/src/version.h>\n", text=True, timeout=30)
    defines = dict(re.findall(r'^#define\s+(\w+)\s+"([^"\n]*)"', macros, re.MULTILINE))
    fields = ["GIT_COMMIT_HASH", *(macro for _, macro in ABI_COMPONENTS)]
    missing = [field for field in fields if not defines.get(field)]
    if missing:
        raise ValueError("Versões ausentes nos headers: " + ", ".join(missing))
    return defines["GIT_COMMIT_HASH"] + "".join(f"_{key}_{defines[macro].rsplit('.', 1)[0]}"
                                                for key, macro in ABI_COMPONENTS)


def verify_abi(expected=None):
    binary = installed_abi()
    headers = header_abi()
    if binary != headers:
        raise ValueError(f"Headers de outra build.\nExecutável: {binary}\nHeaders: {headers}")
    if expected is not None and binary != expected:
        raise ValueError("A ABI do Hyprland mudou durante a compilação. Execute o reparo novamente.")
    return binary


def regular(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        raise ValueError(f"Arquivo regular do usuário esperado: {path}")
    return path.read_bytes()


def replace(path, payload, mode):
    fd, name = tempfile.mkstemp(prefix=".reparo-abi-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def install(live, built, backup):
    for name in HELPERS:
        if regular(built / name) != regular(live / name):
            raise ValueError(f"O auxiliar instalado difere do commit que foi compilado: {live / name}")

    candidates, originals, modes = {}, {}, {}
    for name in PLUGINS:
        candidate = regular(built / name)
        if not candidate.startswith(b"\x7fELF"):
            raise ValueError(f"Biblioteca gerada inválida: {built / name}")
        target = live / name
        originals[target] = regular(target)
        modes[target] = stat.S_IMODE(target.stat().st_mode)
        candidates[target] = candidate

    for target in originals:
        original = backup / "originais" / target.relative_to(live)
        original.parent.mkdir(parents=True, exist_ok=True)
        replace(original, originals[target], modes[target])
    print(f"Binários anteriores guardados em {backup / 'originais'}", flush=True)

    require_offline()
    changed = []
    try:
        for target, candidate in candidates.items():
            if regular(target) != originals[target]:
                raise ValueError(f"O binário mudou durante o preparo: {target}")
            if candidate != originals[target]:
                changed.append(target)
                replace(target, candidate, modes[target])
    except (OSError, ValueError, KeyboardInterrupt):
        for target in reversed(changed):
            try:
                current = regular(target)
                if current == candidates[target]:
                    replace(target, originals[target], modes[target])
                elif current != originals[target]:
                    print(f"Restauração pendente para {target}. Consulte {backup / 'originais'}.", file=sys.stderr)
            except (OSError, ValueError) as error:
                print(f"Restauração pendente para {target}: {error}", file=sys.stderr)
        raise
    print(f"Reparo aplicado. {len(changed)} bibliotecas substituídas. Entre no Hyprland para verificar.")


def repair(repo, jobs):
    require_offline()
    validator = repo / "tools/validar-build-hyprland.py"
    if not validator.is_file():
        validator = Path.home() / "Downloads/validar-build-hyprland.py"
    if not validator.is_file():
        raise FileNotFoundError(f"Validador ausente em {repo / 'tools'} e em Downloads.")

    abi = verify_abi()
    print(f"ABI confirmada: {abi}", flush=True)
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    base = data / "hyprland-rebuild"
    live = base / "plugins"
    if not live.is_dir():
        raise FileNotFoundError(f"Pasta de plugins instalada ausente: {live}")
    backups = base / "backups"
    backups.mkdir(parents=True, exist_ok=True)

    with (backups / ".reparo-abi.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        backup = Path(tempfile.mkdtemp(prefix="reparo-abi-", dir=backups))
        build_data = backup / "compilacao"
        command = [sys.executable, "-B", validator, "--repo", repo, "--jobs", str(jobs)]
        subprocess.run(command, check=True, env=dict(os.environ, XDG_DATA_HOME=str(build_data)))
        results = list((build_data / "hyprland-rebuild/validacoes-git").glob("build-*/plugins"))
        if len(results) != 1:
            raise ValueError(f"Não encontrei um resultado de compilação único em {build_data}")
        verify_abi(abi)
        install(live, results[0], backup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.home() / "Projetos/hyprland-window-control-sha256")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs precisa ser pelo menos 1")
    if os.geteuid() == 0:
        raise ValueError("Rode como seu usuário, sem sudo.")
    repair(args.repo.expanduser().resolve(strict=True), args.jobs)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Erro: {error}")
    except KeyboardInterrupt:
        sys.exit("Reparo interrompido.")
