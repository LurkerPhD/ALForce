#!/usr/bin/env python3
"""Custom test: per-file Fortran flags come from compile_commands.json.

The Fortran reference is compiled from the command lines recorded in
compile_commands.json (worker_i4.f90 has no integer-size flag, worker_i8.f90
has -fdefault-integer-8).  deepf2c must read the same file and convert each
source with its own flags.  The two workers print ``huge(0)`` for their
default INTEGER kind, so the output lines differ when per-file flags are
honoured.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def parse_commands(test_dir: Path) -> list[dict]:
    raw = json.loads((test_dir / "compile_commands.json").read_text())
    commands = []
    for entry in raw:
        directory = Path(entry.get("directory", "."))
        if not directory.is_absolute():
            directory = test_dir / directory
        file = Path(entry.get("file"))
        if not file.is_absolute():
            file = directory / file
        args = entry.get("arguments")
        if args is None and entry.get("command"):
            import shlex
            args = shlex.split(entry["command"])
        commands.append({
            "file": file.resolve(),
            "args": list(args or []),
        })
    return commands


def gfortran_flag_to_fc(arg: str, fc: str) -> str:
    if fc == "gfortran":
        return arg
    # The checked-in compile_commands.json is gfortran-centric.  Translate
    # the one flag this test cares about for the Intel reference build.
    if arg == "-fdefault-integer-8":
        return "-i8"
    if arg == "-fdefault-integer-4":
        return "-i4"
    return arg


def build_reference(test_dir: Path, build_dir: Path, fc: str) -> Path:
    work = build_dir / "ref_gap_compile_commands_per_file"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    objects = []
    for cmd in parse_commands(test_dir):
        obj = work / f"{cmd['file'].stem}.o"
        objects.append(obj)
        flags = []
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


def convert_with_deepf2c(test_dir: Path, build_dir: Path, fc: str,
                         proj_root: Path) -> Path:
    work = build_dir / "f2c_gap_compile_commands_per_file"
    output = work / "cpp"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    cmd = [
        sys.executable, str(proj_root / "scripts_v2" / "run_pipeline.py"),
        "--to-step", "transpile",
        "--fc", fc,
        "--output-dir", str(output),
        "--work-dir", str(work / ".f2c_work"),
        "--compile-commands", str(test_dir / "compile_commands.json"),
        "--force",
    ]
    proc = subprocess.run(
        cmd, cwd=proj_root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            "deepf2c conversion failed:\n"
            + "\n".join(proc.stdout.splitlines()[-20:]))
    return output


def build_cpp(output: Path, build_dir: Path, proj_root: Path) -> Path:
    cpp_sources = sorted(output.glob("*.cpp"))
    if not cpp_sources:
        raise RuntimeError("no generated .cpp files")
    exe = build_dir / "cpp_gap_compile_commands_per_file"
    subprocess.run(
        ["g++", "-std=c++17", "-g",
         f"-I{output}", f"-I{proj_root / 'src'}",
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
        output = convert_with_deepf2c(test_dir, build_dir, args.fc, proj_root)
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
    print("PASS: per-file compile_commands.json flags honoured")


if __name__ == "__main__":
    main()
