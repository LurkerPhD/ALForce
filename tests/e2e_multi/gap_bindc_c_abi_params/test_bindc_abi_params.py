#!/usr/bin/env python3
"""
Test: gap_bindc_c_abi_params — a BIND(C) procedure DEFINITION's parameters
must carry the C ABI shape, not the Fortran view types.

The generated C++ body still wants a Fortran view of every dummy, but the
BOUNDARY is the C declaration: a non-VALUE scalar/array is a plain pointer to
the mapped element type, and ``character(kind=c_char)`` (scalar or fixed-size
array) is ``char*`` with NO trailing hidden length argument.

Verifies:
1. The emitted signature uses the C types and contains no ``f2c::`` view type
   and no ``_f2c_len_`` slot.
2. The generated object COMPILES with g++.
3. A plain C caller linking ``c_probe`` (declared with the C types) works.
4. Fortran reference and generated-C++ produce identical output.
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

C_SYMBOL = "c_probe"

# (needle, why) — each is a token of the C ABI shape the C declaration states.
REQUIRED_IN_SIGNATURE = [
    ("char* _p_bmat", "character(kind=c_char) must be a plain char*"),
    ("char* _p_which", "a character(kind=c_char) array must be char* "
                       "(the element), not f2c::array<f2c::fstring<1>>*"),
    ("f2c_r8* _p_x", "a real(c_double) array must be a pointer to its "
                     "element, not f2c::array<f2c_r8>*"),
    ("f2c_i4 n", "a VALUE scalar stays by value"),
]


def signature(gen_cpp: Path) -> str:
    """The emitted definition line for the BIND(C) procedure."""
    for line in gen_cpp.read_text().splitlines():
        if line.startswith(f"void {C_SYMBOL}("):
            return line
    raise RuntimeError(f"no definition of {C_SYMBOL} in {gen_cpp}")


def check_signature(gen_cpp: Path) -> None:
    sig = signature(gen_cpp)
    for needle, why in REQUIRED_IN_SIGNATURE:
        if needle not in sig:
            raise RuntimeError(
                f"emitted BIND(C) signature lacks {needle!r}: {why}\n  {sig}")
    for bad in ("f2c::array<", "f2c::fstring<", "_f2c_len_"):
        if bad in sig:
            raise RuntimeError(
                f"emitted BIND(C) signature carries the Fortran-side {bad!r} "
                f"— the boundary must be the C declaration\n  {sig}")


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
    exe = work / "bindc_abi_cpp"
    main_o = work / "main_cpp.o"
    r = subprocess.run(["gcc", "-c", str(MAIN_C), "-o", str(main_o)],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gcc compile of main.c failed: {r.stderr[-500:]}")
    cpp_o = work / "c_impl_cpp.o"
    r = subprocess.run(
        ["g++", "-std=c++17", "-g", "-fno-strict-aliasing",
         "-I", str(output_dir), "-I", str(PROJ_ROOT / "src" / "alforce"),
         "-c", str(gen_cpp), "-o", str(cpp_o)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ compile failed: {r.stderr[-1500:]}")
    nm = subprocess.run(["nm", str(cpp_o)], capture_output=True, text=True,
                        timeout=60).stdout
    if f" T {C_SYMBOL}" not in nm:
        raise RuntimeError(
            f"generated object does not define {C_SYMBOL!r}; nm shows:\n{nm}")
    r = subprocess.run(["g++", str(main_o), str(cpp_o), "-o", str(exe), "-lm"],
                       capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"C++ link failed (symbol mismatch?): {r.stderr[-500:]}")
    return exe


def build_fortran(work: Path) -> Path:
    """gfortran: compile c_impl.f90 + C caller → reference executable."""
    exe = work / "bindc_abi_fort"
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
    ap.add_argument("--name", default="gap_bindc_c_abi_params")
    ap.add_argument("--build-dir", default=None)
    ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="bindc_abi_test_"))
    try:
        print("  [1/3] pipeline (Fortran → C++)")
        out = work / "gen"
        out.mkdir()
        run_pipeline(out)
        gen_cpp = out / "c_impl.cpp"
        print("  [2/3] emitted BIND(C) signature must carry the C ABI shape")
        check_signature(gen_cpp)
        print("  [3/3] build Fortran reference + generated C++ with C caller")
        fort_exe = build_fortran(work)
        cpp_exe = build_cpp(out, work)
        f_out = subprocess.run([str(fort_exe)], capture_output=True, text=True,
                               timeout=30).stdout.strip()
        c_out = subprocess.run([str(cpp_exe)], capture_output=True, text=True,
                               timeout=30).stdout.strip()
        if f_out != c_out:
            raise RuntimeError(f"output mismatch: Fortran={f_out!r} C++={c_out!r}")
        print(f"  PASS: BIND(C) C-ABI parameters (output={c_out!r})")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
