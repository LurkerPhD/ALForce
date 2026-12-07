#!/usr/bin/env python3
"""Custom test: an empty-INTERFACE module still produces a .cpp translation unit.

The Fortran reference compiles and runs both files, proving the empty module
is legal.  alforce converts only ``empty_mod.f90`` and must emit an empty
translation unit instead of marking the file ``HIR lowering produced no
functions``.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


def build_reference(test_dir: Path, build_dir: Path, fc: str) -> Path:
    work = build_dir / "gen" / "gap_empty_interface_module" / "ref"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    exe = work / "ref"
    subprocess.run(
        [fc, str(test_dir / "main.f90"), str(test_dir / "empty_mod.f90"),
         "-o", str(exe)],
        check=True, cwd=work,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    return exe


def convert_module(test_dir: Path, build_dir: Path, proj_root: Path) -> Path:
    work = build_dir / "gen" / "gap_empty_interface_module" / "f2c"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    output = work / "cpp"
    cmd = [
        sys.executable, str(proj_root / "scripts_v2" / "run_pipeline.py"),
        "--to-step", "transpile",
        "--fc", "gfortran",
        "--output-dir", str(output),
        "--work-dir", str(work / ".f2c_work"),
        "--force",
        str(test_dir / "empty_mod.f90"),
    ]
    proc = subprocess.run(
        cmd, cwd=proj_root,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if proc.returncode != 0:
        raise RuntimeError(
            "alforce conversion failed:\n"
            + "\n".join(proc.stdout.splitlines()[-20:]))
    return output


def compile_artifact(output: Path, proj_root: Path) -> None:
    cpp = output / "empty_mod.cpp"
    if not cpp.exists():
        raise RuntimeError(f"missing generated translation unit: {cpp}")
    subprocess.run(
        ["g++", "-std=c++17", "-c", "-I" + str(output),
         "-I" + str(proj_root / "src" / "alforce"), str(cpp),
         "-o", str(output / "empty_mod.o")],
        check=True, cwd=output.parent,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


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
        ref_out = subprocess.run(
            [str(ref)], cwd=ref.parent,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
        print("reference output:", ref_out.strip())

        output = convert_module(test_dir, build_dir, proj_root)
        compile_artifact(output, proj_root)
    except Exception as e:
        print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)

    print("PASS: empty interface module produced a compilable .cpp")


if __name__ == "__main__":
    main()
