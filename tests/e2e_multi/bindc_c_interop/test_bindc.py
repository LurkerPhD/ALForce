#!/usr/bin/env python3
"""
Test: bindc_c_interop — BIND(C) procedures must use the C calling convention.

Verifies:
1. A BIND(C) subroutine links to a plain C caller under the name `c_add`
   (no module-name mangling, no trailing underscore).
2. The alforce-generated C++ symbol matches the C caller's expectation.
3. Fortran reference and generated-C++ both produce identical output.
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

F90 = TEST_DIR / "c_iface.f90"
MAIN_C = TEST_DIR / "main.c"


def run_pipeline(output_dir: Path):
    cmd = [
        sys.executable, "scripts_v2/run_pipeline.py",
        "--single", str(F90),
        "--output-dir", str(output_dir),
        "--force",
    ]
    r = subprocess.run(cmd, cwd=PROJ_ROOT, capture_output=True, text=True, timeout=120, env=PIPE_ENV)
    if r.returncode != 0:
        raise RuntimeError(f"pipeline failed: {r.stderr[-500:]}")


def build_cpp(output_dir: Path, work: Path) -> Path:
    """Compile the generated .cpp together with the C caller, then link."""
    gen_cpp = output_dir / "c_iface.cpp"
    if not gen_cpp.is_file():
        raise RuntimeError(f"generated c_iface.cpp not found at {gen_cpp}")
    content = gen_cpp.read_text()
    # The generated symbol must be callable as `c_add` by C code.
    if "F2C_ABI_MODULE(c_iface, c_add)" in content:
        raise RuntimeError(
            "BIND(C) failure: generated symbol carries module mangling "
            "F2C_ABI_MODULE(c_iface, c_add); a C caller cannot link it.")
    exe = work / "bindc_cpp"
    # Compile the C caller with a C compiler (C linkage, no C++ mangling),
    # then link it against the generated C++ object.
    main_o = work / "main_cpp.o"
    r = subprocess.run(
        ["gcc", "-c", str(MAIN_C), "-o", str(main_o)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile of main.c failed: {r.stderr[-500:]}")
    cpp_o = work / "c_iface_cpp.o"
    r = subprocess.run(
        ["g++", "-std=c++17", "-g",
         "-I", str(output_dir), "-I", str(PROJ_ROOT / "src" / "alforce"),
         "-c", str(gen_cpp), "-o", str(cpp_o)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ compile failed: {r.stderr[-500:]}")
    r = subprocess.run(
        ["g++", str(main_o), str(cpp_o), "-o", str(exe), "-lm"],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ link failed (symbol mismatch?): {r.stderr[-500:]}")
    return exe


def build_fortran(work: Path) -> Path:
    """gfortran: compile c_iface.f90 + C caller → reference executable."""
    exe = work / "bindc_fort"
    cmd = [
        "gfortran",
        "-c", str(F90), "-o", str(work / "c_iface.o"),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gfortran compile failed: {r.stderr[-500:]}")
    r = subprocess.run(
        ["gcc", "-c", str(MAIN_C), "-o", str(work / "main.o")],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile failed: {r.stderr[-500:]}")
    r = subprocess.run(
        ["gfortran", "-o", str(exe), str(work / "main.o"), str(work / "c_iface.o")],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gfortran link failed: {r.stderr[-500:]}")
    return exe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="bindc_c_interop")
    ap.add_argument("--build-dir", default=None)
    ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="bindc_test_"))
    try:
        print("  [1/3] pipeline (Fortran → C++)")
        out = work / "gen"
        out.mkdir()
        run_pipeline(out)
        print("  [2/3] build Fortran reference + generated C++ with C caller")
        fort_exe = build_fortran(work)
        cpp_exe = build_cpp(out, work)
        print("  [3/3] run both and compare output")
        f_out = subprocess.run([str(fort_exe)], capture_output=True, text=True, timeout=30).stdout.strip()
        c_out = subprocess.run([str(cpp_exe)], capture_output=True, text=True, timeout=30).stdout.strip()
        if f_out != c_out:
            raise RuntimeError(f"output mismatch: Fortran={f_out!r} C++={c_out!r}")
        print(f"  PASS: BIND(C) C interop (output={c_out!r})")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
