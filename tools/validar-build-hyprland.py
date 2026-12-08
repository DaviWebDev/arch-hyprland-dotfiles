#!/usr/bin/env python3
"""Compila os cinco plugins do commit atual em um diretório separado."""

import argparse
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile


MAKE_PLUGINS = (
    ("edge-snap", "edge-snap", "edge-snap.so", ("runner.py", "PREVIEW-LICENSE.txt")),
    ("csd-state-bridge", "csd-state-bridge", "csd-state-bridge.so", ("runner.py", "classes.json")),
    ("snap-layout-resize-sync", "snap-layout-resize-sync", "snap-layout-resize-sync.so", ()),
    ("hyprtab", "hyprtab/plugins/hyprtab", "hyprtab.so", ()),
)


def run(log, *args):
    command = [str(arg) for arg in args]
    print(f"\n$ {shlex.join(command)}", file=log, flush=True)
    result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False)
    if result.returncode:
        raise RuntimeError(f"{command[0]} terminou com código {result.returncode}")


def record_plugin(log, output, name, binary, extras=()):
    with binary.open("rb") as stream:
        header = stream.read(18)
        if len(header) != 18 or header[:4] != b"\x7fELF" or header[5] not in (1, 2):
            raise ValueError(f"Arquivo ELF inválido: {binary}")
        order = "little" if header[5] == 1 else "big"
        if int.from_bytes(header[16:18], order) != 3:
            raise ValueError(f"Era esperada uma biblioteca compartilhada: {binary}")
        stream.seek(0)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()

    for extra in extras:
        if not extra.is_file():
            raise FileNotFoundError(f"Arquivo auxiliar ausente: {extra}")
    path = output / "plugins" / name
    path.mkdir(parents=True)
    for item in (binary, *extras):
        shutil.copy2(item, path / item.name)
    print(f"OK {name} | {binary.name}", flush=True)
    print(f"OK {name} | {digest}  {path / binary.name}", file=log, flush=True)


def validate(repo, jobs):
    if not shutil.which("git"):
        raise RuntimeError("Git não encontrado no PATH.")
    path = subprocess.check_output(["git", "-C", repo, "rev-parse", "--show-toplevel"], text=True).strip()
    if Path(path).resolve() != repo:
        raise ValueError(f"Indique a raiz do repositório: {repo}")
    commit = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    base = data / "hyprland-rebuild/validacoes-git"
    base.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix=f"build-{commit[:7]}-", dir=base))
    report = output / "validacao.txt"
    print(f"Commit {commit[:7]} | relatório em {report}", flush=True)

    failed = []
    with report.open("x", encoding="utf-8") as log:
        print(f"Repositório {repo}\nCommit {commit}", file=log, flush=True)
        try:
            run(log, "pkg-config", "--modversion", "hyprland")
            run(log, "pkg-config", "--print-errors", "--exists", "hyprland", "pixman-1", "libdrm", "xcb")
        except (OSError, RuntimeError) as error:
            print(f"ERRO {error}", file=log, flush=True)
            raise

        with tempfile.TemporaryDirectory(prefix="fontes-", dir=output) as scratch:
            source = Path(scratch) / "repo"
            run(log, "git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet", "--local",
                "--no-hardlinks", "--no-checkout", "--", repo, source)
            run(log, "git", "-C", source, "-c", "core.hooksPath=/dev/null", "checkout", "--quiet", "--detach", commit)

            print("Executando os testes do motor", flush=True)
            try:
                run(log, sys.executable, "-B", source / "menu/snap-layout-apply.py", "--testar")
                print("OK testes do motor", flush=True)
            except (OSError, RuntimeError) as error:
                failed.append("testes do motor")
                print(f"ERRO testes do motor | {error}", file=log, flush=True)

            for name, relative, binary, extras in MAKE_PLUGINS:
                print(f"Compilando {name}", flush=True)
                directory = source / "plugins" / relative
                try:
                    if not (directory / "Makefile").is_file():
                        raise FileNotFoundError(f"Makefile ausente em {directory}")
                    run(log, "make", "-C", directory, "-j", jobs)
                    record_plugin(log, output, name, directory / binary, tuple(directory / f for f in extras))
                except (OSError, RuntimeError, ValueError) as error:
                    failed.append(name)
                    print(f"ERRO {name} | {error}", file=log, flush=True)
                    print(f"Falhou {name}. Detalhes no relatório.", flush=True)

            name = "omarchy-titlebars"
            print(f"Compilando {name}", flush=True)
            directory = source / "plugins" / name
            build = Path(scratch) / "titlebars-build"
            try:
                run(log, "cmake", "--version")
                run(log, "cmake", "-S", directory, "-B", build, "-DCMAKE_BUILD_TYPE=Release")
                run(log, "cmake", "--build", build, "--parallel", jobs)
                record_plugin(log, output, name, build / "titlebars.so")
            except (OSError, RuntimeError, ValueError) as error:
                failed.append(name)
                print(f"ERRO {name} | {error}", file=log, flush=True)

        summary = "Falhas em " + ", ".join(failed) if failed else "Cinco plugins compilados e testes do motor aprovados."
        print(f"\n{summary}", file=log, flush=True)
    print(summary, flush=True)
    print(f"Relatório em {report}", flush=True)
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.home() / "Projetos/hyprland-window-control")
    parser.add_argument("--jobs", type=int, default=2, help="processos paralelos por plugin, padrão 2")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs precisa ser pelo menos 1")
    return validate(args.repo.expanduser().resolve(strict=True), args.jobs)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f"Erro: {error}")
    except KeyboardInterrupt:
        sys.exit("Compilação interrompida.")
