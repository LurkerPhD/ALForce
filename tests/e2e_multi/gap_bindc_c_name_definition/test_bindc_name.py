#!/usr/bin/env python3
"""
Test: gap_bindc_c_name_definition — BIND(C, NAME=) on a top-level procedure
DEFINITION must be the emitted C symbol.

Verifies:
1. The generated C++ defines the exact symbol from NAME= (``c_add_c``) with C
   linkage — verified with ``nm`` on the compiled object: ``T c_add_c`` and NO
   ``T c_add`` (the Fortran identifier).
2. A plain C caller invoking ``c_add_c`` links against the generated C++.
3. Fortran reference and generated-C++ produce identical output.
"""
import sys
import os
import subprocess
import tempfile
import shutil
import argparse
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
PROJ_ROOT = TEST_DIR.parent.parent.parent
PIPE_ENV = {**os.environ, "PYTHONPATH": str(PROJ_ROOT)}

F90 = TEST_DIR / "c_impl.f90"
MAIN_C = TEST_DIR / "main.c"

C_NAME = "c_add_c"      # from bind(c, name="c_add_c")
FORTRAN_NAME = "c_add"  # the Fortran identifier


def run_pipeline(output_dir: Path):
    cmd = [
        sys.executable, "scripts_v2/run_pipeline.py",
        "--single", str(F90),
        "--output-dir", str(output_dir),
        "--force",
    ]
    r = subprocess.run(cmd, cwd=PROJ_ROOT, capture_output=True, text=True,
                       timeout=120, env=PIPE_ENV)
    if r.returncode != 0:
        raise RuntimeError(f"pipeline failed: {r.stderr[-500:]}")


def build_cpp(output_dir: Path, work: Path) -> Path:
    """Compile the generated .cpp together with the C caller, then link."""
    gen_cpp = output_dir / "c_impl.cpp"
    if not gen_cpp.is_file():
        raise RuntimeError(f"generated c_impl.cpp not found at {gen_cpp}")
    exe = work / "bindc_name_cpp"
    main_o = work / "main_cpp.o"
    r = subprocess.run(["gcc", "-c", str(MAIN_C), "-o", str(main_o)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile of main.c failed: {r.stderr[-500:]}")
    cpp_o = work / "c_impl_cpp.o"
    r = subprocess.run(
        ["g++", "-std=c++17", "-g",
         "-I", str(output_dir), "-I", str(PROJ_ROOT / "src" / "alforce"),
         "-c", str(gen_cpp), "-o", str(cpp_o)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ compile failed: {r.stderr[-500:]}")
    # The DEFINITION symbol is the NAME=, and the Fortran identifier must NOT
    # also be defined (that would mean the NAME= was ignored).
    nm = subprocess.run(["nm", str(cpp_o)], capture_output=True, text=True,
                        timeout=60).stdout
    if f" T {C_NAME}" not in nm:
        raise RuntimeError(
            f"generated object does not define the BIND(C) NAME= symbol "
            f"{C_NAME!r}; nm shows:\n{nm}")
    if f" T {FORTRAN_NAME}\n" in nm or f" T {FORTRAN_NAME}" in nm.split():
        raise RuntimeError(
            f"generated object defines the Fortran identifier {FORTRAN_NAME!r} "
            f"instead of the BIND(C) NAME= {C_NAME!r}; nm shows:\n{nm}")
    r = subprocess.run(["g++", str(main_o), str(cpp_o), "-o", str(exe), "-lm"],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ link failed (symbol mismatch?): {r.stderr[-500:]}")
    return exe


def build_fortran(work: Path) -> Path:
    """gfortran: compile c_impl.f90 + C caller → reference executable."""
    exe = work / "bindc_name_fort"
    r = subprocess.run(["gfortran", "-c", str(F90), "-o", str(work / "c_impl.o")],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gfortran compile failed: {r.stderr[-500:]}")
    r = subprocess.run(["gcc", "-c", str(MAIN_C), "-o", str(work / "main.o")],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile failed: {r.stderr[-500:]}")
    r = subprocess.run(["gfortran", "-o", str(exe), str(work / "main.o"),
                        str(work / "c_impl.o")],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gfortran link failed: {r.stderr[-500:]}")
    return exe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="gap_bindc_c_name_definition")
    ap.add_argument("--build-dir", default=None)
    ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="bindc_name_test_"))
    try:
        print("  [1/3] pipeline (Fortran → C++)")
        out = work / "gen"
        out.mkdir()
        run_pipeline(out)
        print("  [2/3] build Fortran reference + generated C++ with C caller")
        fort_exe = build_fortran(work)
        cpp_exe = build_cpp(out, work)
        print("  [3/3] run both and compare output")
        f_out = subprocess.run([str(fort_exe)], capture_output=True, text=True,
                               timeout=30).stdout.strip()
        c_out = subprocess.run([str(cpp_exe)], capture_output=True, text=True,
                               timeout=30).stdout.strip()
        if f_out != c_out:
            raise RuntimeError(f"output mismatch: Fortran={f_out!r} C++={c_out!r}")
        print(f"  PASS: BIND(C, NAME=) definition symbol (output={c_out!r})")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
