#!/usr/bin/env python3
"""Custom test: per-file conversion flags come from the corpus's protocol.

The test project declares an entry JSON (f2c_project.json) whose ``protocol``
is a compile-database superset.  Each source file gets its own command line in
the protocol's ``compilation`` array, and alforce must honour the flags that
affect its conversion:

  * -fdefault-integer-8 / -fdefault-integer-4
  * -fdefault-real-8    / -fdefault-real-4
  * -fno-automatic      (local SAVE semantics)
  * -finit-local-zero   (uninitialized locals zeroed)
  * -I <dir>            (per-file INCLUDE resolution)
  * -ffixed-form        (format override)

The Fortran reference is built from that SAME array, so the screen output
proves both integer/real widths and the SAVE difference — and there is only
one description of the corpus for reference and converter to agree on.
"""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path


def parse_commands(test_dir: Path) -> list[dict]:
    """Parse and normalize the checked-in protocol's compilation half.

    The protocol is a compile-database SUPERSET, so its ``compilation`` array
    is exactly the standard format — the same file serves both the Fortran
    reference build below and alforce, which is the point of there being one
    description of the corpus.
    """
    raw = json.loads(
        (test_dir / "protocol_fortran.json").read_text())["compilation"]
    commands: list[dict] = []
    for entry in raw:
        directory = Path(entry.get("directory", "."))
        if not directory.is_absolute():
            directory = test_dir / directory
        directory = directory.resolve()

        file = Path(entry.get("file"))
        if not file.is_absolute():
            file = directory / file
        file = file.resolve()

        args = entry.get("arguments")
        if args is None and entry.get("command"):
            args = shlex.split(entry["command"])
        args = list(args or [])

        # Resolve -I paths against the command's directory.
        normalized: list[str] = []
        i = 0
        while i < len(args):
            arg = args[i]
            if arg == "-I" and i + 1 < len(args):
                i += 1
                inc = Path(args[i])
                normalized.append(
                    "-I" + (str(inc) if inc.is_absolute()
                            else str((directory / inc).resolve())))
            elif arg.startswith("-I") and len(arg) > 2:
                inc = Path(arg[2:])
                normalized.append(
                    "-I" + (str(inc) if inc.is_absolute()
                            else str((directory / inc).resolve())))
            else:
                normalized.append(arg)
            i += 1

        commands.append({"file": file, "args": normalized})
    return commands


def gfortran_flag_to_fc(arg: str, fc: str) -> str:
    if fc == "gfortran":
        return arg
    return {
        "-fdefault-integer-8": "-i8",
        "-fdefault-integer-4": "-i4",
        "-fdefault-real-8": "-r8",
        "-fdefault-real-4": "-r4",
        "-fno-automatic": "-save",
        "-ffixed-form": "-fixed",
        "-ffree-form": "-free",
        "-finit-local-zero": "-zero",
    }.get(arg, arg)


def build_reference(test_dir: Path, build_dir: Path, fc: str) -> Path:
    work = build_dir / "gen" / "gap_compile_commands_per_file" / "ref"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    objects: list[Path] = []
    for cmd in parse_commands(test_dir):
        obj = work / f"{cmd['file'].stem}.o"
        objects.append(obj)

        flags: list[str] = []
        skip_next = False
        for a in cmd["args"][1:]:
            if skip_next:
                skip_next = False
                continue
            if a == "-o":
                skip_next = True
                continue
            if Path(a).name == cmd["file"].name:
                continue
            if Path(a).resolve() == cmd["file"]:
                continue
            flags.append(gfortran_flag_to_fc(a, fc))

        subprocess.run(
            [fc, *flags, str(cmd["file"]), "-o", str(obj)],
            check=True, cwd=work,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    exe = work / "ref"
    subprocess.run(
        [fc, *[str(o) for o in objects], "-o", str(exe)],
        check=True, cwd=work,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return exe


def run_exe(exe: Path) -> str:
    proc = subprocess.run(
        [str(exe)], cwd=exe.parent,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return proc.stdout


def convert_with_alforce(test_dir: Path, build_dir: Path,
                         proj_root: Path) -> Path:
    """Convert through the checked-in entry JSON."""
    work = build_dir / "gen" / "gap_compile_commands_per_file" / "f2c"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    project_copy = work / "project"
    shutil.copytree(test_dir, project_copy, dirs_exist_ok=True)

    cmd = [
        sys.executable,
        str(proj_root / ".github" / "skills" / "convert"
            / "scripts" / "convert_project.py"),
        "-p", str(project_copy / "f2c_project.json"),
        "--init", "--force",
    ]
    proc = subprocess.run(
        cmd, cwd=proj_root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            "alforce conversion failed:\n"
            + "\n".join(proc.stdout.splitlines()[-30:]))
    return project_copy / "cpp_candidates"


def build_cpp(output: Path, build_dir: Path, proj_root: Path) -> Path:
    cpp_sources = sorted(output.rglob("*.cpp"))
    if not cpp_sources:
        raise RuntimeError(f"no generated .cpp files under {output}")
    exe = build_dir / "gen" / "gap_compile_commands_per_file" / "cpp_gap_compile_commands_per_file"
    include_args = [f"-I{output}", f"-I{proj_root / 'src' / 'alforce'}"]
    include_args += [f"-I{p.parent}" for p in cpp_sources]
    subprocess.run(
        ["g++", "-std=c++17", "-g",
         *include_args,
         *[str(p) for p in cpp_sources], "-lm", "-o", str(exe)],
        check=True, cwd=build_dir,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return exe


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fc", required=True)
    parser.add_argument("--test-dir", required=True, type=Path)
    parser.add_argument("--build-dir", required=True, type=Path)
    args = parser.parse_args()

    test_dir = args.test_dir.resolve()
    build_dir = args.build_dir.resolve()
    proj_root = Path(__file__).resolve().parents[3]

    try:
        ref = build_reference(test_dir, build_dir, args.fc)
        expected = run_exe(ref)
        output = convert_with_alforce(test_dir, build_dir, proj_root)
        cpp = build_cpp(output, build_dir, proj_root)
        actual = run_exe(cpp)
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)

    print("reference output:")
    print(expected, end="")
    print("cpp output:")
    print(actual, end="")
    if actual != expected:
        print(f"FAIL: output differs\nexpected={expected!r} actual={actual!r}",
              file=sys.stderr)
        sys.exit(1)
    print("PASS: per-file protocol flags honoured")


if __name__ == "__main__":
    main()
