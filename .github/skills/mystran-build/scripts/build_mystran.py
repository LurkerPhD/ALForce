#!/usr/bin/env python3
"""
MYSTRAN Unified Build Script
=============================
Builds MYSTRAN from source. Two modes:

  * Pure Fortran (no --f2c-state)  → CMake + Ninja
  * Mixed F/C++  (--f2c-state)     → overlay approach: copy sources, replace .f with .cpp

Exports API functions used by edd_loop:
  _build_fort, _build_mixed, _get_flags, _setup_build_dir,
  _regenerate_makefiles, BINARY_NAME, _ts, _reset_ts, _reset_step_ts

Usage:
    pypy3 build_mystran.py                                       # Pure Fortran
    pypy3 build_mystran.py --f2c-state path/to/f2c_state.json    # Mixed F/C++
    pypy3 build_mystran.py --clean
    pypy3 build_mystran.py --mode release
"""

from __future__ import annotations

import sys
import shutil
import subprocess
import argparse
import json
import time
import re
from pathlib import Path
from os import cpu_count

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
MYSTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN"
RUNTIME_DIR   = PROJECT_ROOT / "src"
DEFAULT_BUILD_DIR = PROJECT_ROOT / "build_mystran"

BINARY_NAME = 'mystran'

# Pin the embedded BLAS/LAPACK to 64-byte function alignment.
#
# Rationale (measured, 2026-09-12): a hot function's speed depends on which
# 64-byte phase its code sits at. Same machine code, same data, only the link
# address moved -> instructions IDENTICAL, cycles +31.5%,
# stalled-cycles-frontend 0.275G -> 4.871G (17.7x). Minimal reproduction:
# tests/perf/repro_code_alignment/.
#
# For MYSTRAN the affected routines are the third-party BLAS: dgemv_ accounts
# for 87% and dtrsv_ 12% of the measured cycle excess. Both the C++ build and
# the pure-Fortran reference put dgemv_ in a bad phase (mod 64 = 16 and 32),
# so this is applied to BOTH — aligning only the C++ side would improve the
# gate's printed curr/origin ratio merely by leaving the denominator unlucky.
#
# Scoped to BLAS-only rather than global on evidence: global
# -falign-functions=64 measured 48.691-49.510s against BLAS-only 48.042-48.653s
# (non-overlapping ranges), i.e. aligning everything pushes some non-BLAS
# function into a bad phase. BLAS-only also costs +4 KB instead of +303 KB.
#
# This is NOT an f2c codegen issue; it is a code-layout property of any large
# program, and it is why a codegen change with identical instruction counts can
# still move wall time by double digits.
DEFAULT_BLAS_FLAGS = '-falign-functions=64'

_C = {
    'green': '\033[32m', 'red': '\033[31m',
    'yellow': '\033[33m', 'cyan': '\033[36m',
    'bold': '\033[1m', 'reset': '\033[0m',
}

# ── Timestamp / elapsed tracking ──────────────────────────────
# Prefer the unified log timing, matching the module name the current
# process already uses: inside an EDD process ``scripts_v2`` is on
# sys.path and the process imports ``edd.log``, so ``from edd.log import``
# reuses the SAME module instance (same step clock).  ``scripts_v2.edd.log``
# is only reached for standalone runs; a local copy is the last resort.
def _import_unified(*names):
    for pkg in ('edd.log', 'scripts_v2.edd.log'):
        try:
            mod = __import__(pkg, fromlist=names)
            if all(hasattr(mod, n) for n in names):
                return mod
        except ImportError:
            continue
    return None


_unified_log = _import_unified('ts', 'reset_ts', 'reset_step_ts')
if _unified_log is not None:
    _ts = _unified_log.ts
    _reset_ts = _unified_log.reset_ts
    _reset_step_ts = _unified_log.reset_step_ts
else:
    _START_TS = time.monotonic()
    _STEP_TS = time.monotonic()


    def _ts(step_override: float | None = None) -> str:
        """Combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``."""
        global _STEP_TS
        now = time.monotonic()
        if step_override is not None:
            step = step_override
        else:
            step = now - _STEP_TS
            _STEP_TS = now
        total = now - _START_TS
        return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


    def _reset_ts() -> None:
        global _START_TS, _STEP_TS
        now = time.monotonic()
        _START_TS = now
        _STEP_TS = now


    def _reset_step_ts() -> None:
        global _STEP_TS
        _STEP_TS = time.monotonic()


def _info(msg: str) -> None:
    print(f"    {_C['cyan']}{_ts()}{_C['reset']} {msg}")


def _warn(msg: str) -> None:
    print(f"    {_C['yellow']}{_ts()}{_C['reset']} [WARN] {msg}", file=sys.stderr)


def _ok(msg: str) -> None:
    print(f"    {_C['green']}{_ts()}{_C['reset']} {msg}")


def _err(msg: str) -> None:
    print(f"    {_C['red']}{_ts()}{_C['reset']} ERROR: {msg}", file=sys.stderr)


# ── Compiler flags ────────────────────────────────────────────

def _get_flags(mode: str) -> tuple[str, str]:
    """Return (fflags, cxxflags)."""
    if mode in ("release", "relwithdebinfo"):
        fflags = '-O2 -w -fno-range-check -fno-automatic -fallow-argument-mismatch -fallow-invalid-boz'
        cxxflags = '-std=c++17 -O2 -fcf-protection=none -fno-strict-aliasing'
    else:
        fflags = '-O0 -g -w -fno-range-check -fno-automatic -fallow-argument-mismatch -fallow-invalid-boz'
        cxxflags = '-std=c++17 -O0 -g -fcf-protection=none -fno-strict-aliasing'
    return fflags, cxxflags



def _infer_build_type(fflags: str) -> str:
    """fflags → CMake build type: -O2+-g → relwithdebinfo, -O2 → release."""
    if '-O2' in fflags and '-g' in fflags:
        return 'relwithdebinfo'
    if '-O2' in fflags:
        return 'release'
    return 'debug'
# ── Utility ───────────────────────────────────────────────────

_FORTRAN_EXTS = {'.f', '.f90', '.f95', '.f03', '.f08', '.for', '.f77'}


def _is_fortran_src(p: Path) -> bool:
    return p.suffix.lower() in _FORTRAN_EXTS


# ── Setup ─────────────────────────────────────────────────────

def _setup_build_dir(build_dir: Path, cpp_candidates_dir: Path | None = None) -> None:
    """Create bin/ dir and symlink cpp_candidates."""
    (build_dir / 'bin').mkdir(parents=True, exist_ok=True)
    cpp_candidates = cpp_candidates_dir or (build_dir / 'cpp_candidates')
    link = build_dir / 'cpp_candidates'
    if cpp_candidates.resolve() != link.resolve() and cpp_candidates.exists():
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            shutil.rmtree(link)
        try:
            link.symlink_to(cpp_candidates.resolve())
        except OSError:
            pass
    (build_dir / 'bin').mkdir(parents=True, exist_ok=True)


def _setup_pch_dir(build_dir: Path) -> None:
    """No-op: MYSTRAN does not use PCH."""
    pass


def _clean_objects(build_dir: Path) -> None:
    """Delete CMake build dir to force full rebuild."""
    build_out = build_dir / '_build'
    if build_out.exists():
        shutil.rmtree(build_out)


# ── Overlay management ───────────────────────────────────────

def _link_cpp_candidates(overlay_dir: Path, cpp_candidates: Path) -> None:
    """Point ``overlay/cpp_candidates`` at *cpp_candidates*, re-pointing a
    stale symlink.

    The overlay build's generated-header include path must always match the
    pipeline output currently being converted.  A leftover symlink to an old
    target_dir silently compiles every batch against stale headers after each
    reconvert (observed: overlay link stuck on ``benchmarks/build_mystran``
    for two days while reconverts wrote fresh output to ``build_mystran``).
    """
    if not cpp_candidates.exists():
        return
    link = overlay_dir / 'cpp_candidates'
    if link.is_symlink():
        if link.resolve() == cpp_candidates.resolve():
            return  # already correct
        link.unlink()
    elif link.exists():
        shutil.rmtree(link)
    try:
        link.symlink_to(cpp_candidates.resolve())
    except OSError:
        pass


def _ensure_overlay(build_dir: Path,
                     cpp_candidates: Path | None = None,
                     extra_cxx_flags: str = '',
                     extra_blas_flags: str = DEFAULT_BLAS_FLAGS) -> Path:
    """Create overlay dir under build_dir if it doesn't exist."""
    overlay_dir = build_dir / 'src_overlay'
    if overlay_dir.exists():
        if cpp_candidates:
            _link_cpp_candidates(overlay_dir, cpp_candidates)
        return overlay_dir

    _info("Creating source overlay (first time)...")
    shutil.copytree(MYSTRAN_ROOT / "Source", overlay_dir / "Source")
    shutil.copytree(MYSTRAN_ROOT / "submodules", overlay_dir / "submodules",
                    ignore=shutil.ignore_patterns('*.git', '.git*'))

    for name in ["CMakeLists.txt", "LICENSE.txt", "README.md",
                  "mystran.rc", "dependencies_licenses",
                  "Build_Test_Cases", "dev_docs"]:
        src = MYSTRAN_ROOT / name
        dst = overlay_dir / name
        if src.is_file() and src.exists():
            shutil.copy2(src, dst)
        elif src.is_dir() and src.exists():
            shutil.copytree(src, dst, dirs_exist_ok=True)

    for fname in ["STATIC_LICENSES_GENERATED.F90.inc",
                  "BUILD_INFO_GENERATED.F90.inc"]:
        src = MYSTRAN_ROOT / "Source" / "INCLUDE" / fname
        dst = overlay_dir / "Source" / "INCLUDE" / fname
        if src.exists():
            shutil.copy2(src, dst)

    # Symlink cpp_candidates into overlay root
    if cpp_candidates:
        _link_cpp_candidates(overlay_dir, cpp_candidates)

    # Modify CMakeLists.txt for C++ support
    cmake_path = overlay_dir / "CMakeLists.txt"
    cmake_text = cmake_path.read_text()
    cmake_text = cmake_text.replace(
        'enable_language(Fortran)',
        'enable_language(Fortran)\nenable_language(CXX)')
    old_exec = (
        'add_executable(\n'
        '  mystran\n'
        '  ${ALL_FORTRAN_FILES}\n'
        '  ${SLU_DRIVER}\n')
    new_exec = (
        'file(GLOB_RECURSE ALL_CPP_FILES\n'
        '  "${CMAKE_SOURCE_DIR}/*.cpp")\n'
        '\n'
        'add_executable(\n'
        '  mystran\n'
        '  ${ALL_FORTRAN_FILES}\n'
        '  ${ALL_CPP_FILES}\n'
        '  ${SLU_DRIVER}\n')
    cmake_text = cmake_text.replace(old_exec, new_exec)
    runtime_include = str(RUNTIME_DIR).replace('\\', '/')
    cmake_text = cmake_text.replace(
        'include_directories("${CMAKE_SOURCE_DIR}/INCLUDE")',
        f'include_directories("${{CMAKE_SOURCE_DIR}}/INCLUDE")\n'
        f'include_directories("{runtime_include}")\n'
        f'include_directories("${{PROJECT_SOURCE_DIR}}/cpp_candidates")')
    # Precompiled header: runtime/common.h force-includes the whole runtime
    # (array/io/write/intrinsics/...), so every generated TU re-parses the
    # same ~160k-line preprocessed header set.  A PCH caches that parse.
    #
    # The PCH is only used if its preprocessor state matches the consuming
    # TU's at the #include; otherwise GCC silently ignores it and every TU
    # re-parses anyway (a no-op, not an error).  Generated TUs #define the
    # gfortran F2C_* macros (empty) before including common.h — MYSTRAN builds
    # with gfortran (see _get_flags) — so the target must define the same
    # empty-valued macros.  CMake reuses the target's own flags for the PCH,
    # so there is no separate PCHFLAGS to keep in sync (unlike NASTRAN's
    # hand-written makefile, which had to strip -fPIC).
    cmake_text = cmake_text.rstrip() + (
        '\n\n'
        'target_compile_definitions(mystran PRIVATE\n'
        '  F2C_COMPILER_GFORTRAN= F2C_ABI_GFORTRAN= F2C_FC_GFORTRAN=)\n'
        # The COMPILE_LANGUAGE guard is required: mystran also compiles C
        # sources (bundled SUPERLU/GKlib/LAPACK), and an unguarded PCH makes
        # CMake build a C precompiled header for common.h too — which is a
        # C++ header (cstdint/vector) and fails.  Restricting the header to
        # the CXX language keeps the PCH to the generated TUs only.
        '# PCH only for the generated C++ TUs (not the bundled C sources)\n'
        'target_precompile_headers(mystran PRIVATE\n'
        f'  "$<$<COMPILE_LANGUAGE:CXX>:{runtime_include}/runtime/common.h>")\n')
    # Extra C++-only options, opt-in from the command line.  Used to A/B a
    # code-layout fix: a hot function's performance depends on its 64-byte
    # address phase (measured — see tests/perf/repro_code_alignment/), so
    # --extra-cxx-flags=-falign-functions=64 pins every function to a known
    # phase.  Language-guarded for the same reason the PCH is: mystran also
    # compiles bundled C sources, and gcc rejects Fortran-only flags there.
    if extra_cxx_flags:
        cmake_text = cmake_text.rstrip() + (
            '\n\n'
            'target_compile_options(mystran PRIVATE\n'
            f'  "$<$<COMPILE_LANGUAGE:CXX>:{extra_cxx_flags}>")\n')
        _info(f"extra C++ flags: {extra_cxx_flags}")
    # Scoped alternative to --extra-fflags: pin only the embedded BLAS.
    #
    # The options MUST go on the OBJECT libraries, not on the ``blas`` library
    # that name-aliases them.  ``add_library(${BLASLIB} $<TARGET_OBJECTS:...>)``
    # only aggregates already-compiled objects; it compiles no source, so
    # ``target_compile_options(blas ...)`` silently changes nothing.  The
    # compile units are ``${BLASLIB}_obj`` — see
    # BLAS/SRC/CMakeLists.txt:121 add_library(${BLASLIB}_obj OBJECT ${SOURCES}),
    # with the 64-bit variant at :128.  Same trap family as
    # --cpp-candidates-without---f2c-state: it fails quietly.
    #
    # This text is appended AFTER add_subdirectory(.../lapack) in the MYSTRAN
    # CMakeLists, so the targets already exist at configure time.
    if extra_blas_flags:
        cmake_text = cmake_text.rstrip() + (
            '\n\n'
            '# Scoped layout options for the embedded BLAS only (see the\n'
            '# build script for why these are OBJECT libraries).\n'
            'foreach(_t blas_obj blas_64_obj lapack_obj lapack_64_obj)\n'
            '  if(TARGET ${_t})\n'
            f'    target_compile_options(${{_t}} PRIVATE {extra_blas_flags})\n'
            '  endif()\n'
            'endforeach()\n')
        _info(f"extra BLAS-only flags: {extra_blas_flags}")
    cmake_path.write_text(cmake_text)

    return overlay_dir


def _find_source_path(overlay_dir: Path, stem: str) -> Path | None:
    """Locate a Fortran source file in the overlay by its basename.

    MYSTRAN source directories are nested (e.g. ``LK1/L1A/foo.f90``) while
    f2c_state keys use only the immediate parent directory (``L1A/foo.f90``).
    Stems are globally unique, so basename lookup is unambiguous and keeps
    both the pipeline state and the CMake overlay independent of directory
    depth.
    """
    stem_p = Path(stem)
    source_root = overlay_dir / "Source"
    direct = source_root / stem_p
    if direct.exists():
        return direct
    for candidate in source_root.rglob(stem_p.name):
        if candidate.stem == stem_p.stem and _is_fortran_src(candidate):
            return candidate
    return None


def _apply_cpp_replacement(overlay_dir: Path, stem: str,
                            cpp_candidates: Path) -> None:
    """Replace one .f/.f90 file with .cpp in the overlay."""
    stem_p = Path(stem)
    f_path = _find_source_path(overlay_dir, stem)
    if f_path is None:
        _warn(f"source not found: {stem}")
        return

    cpp_src = cpp_candidates / stem_p.parent / (stem_p.stem + '.cpp')
    if not cpp_src.exists():
        _warn(f".cpp not found: {cpp_src}")
        return

    cpp_dst = f_path.with_suffix('.cpp')
    shutil.copy2(cpp_src, cpp_dst)
    f_path.unlink()
    h_src = cpp_src.with_suffix('.h')
    if h_src.exists():
        shutil.copy2(h_src, cpp_dst.with_suffix('.h'))


def _find_cpp_destination(overlay_dir: Path, stem: str) -> Path | None:
    """Return the overlay path that should hold *stem*'s .cpp output.

    For already-converted stems the original Fortran file is gone, so
    :func:`_find_source_path` returns ``None``.  CMake's glob still sees the
    existing ``<stem>.cpp`` — locate it so the mixed-build loop doesn't try to
    re-apply (and warn about) a replacement that is already in place.
    """
    stem_p = Path(stem)
    source_root = overlay_dir / "Source"
    for candidate in source_root.rglob(stem_p.stem + ".cpp"):
        if candidate.stem == stem_p.stem:
            return candidate
    return None


def _find_source_in(src_root: Path, stem: str) -> Path | None:
    """Locate a Fortran source file in *src_root* by its stem basename.

    Mirrors :func:`_find_source_path` but against an arbitrary source root
    (used to fetch the ORIGINAL Fortran file for a targeted overlay restore).
    """
    stem_p = Path(stem)
    direct = src_root / stem_p
    if direct.exists() and _is_fortran_src(direct):
        return direct
    # Match by basename prefix (``X.*``) rather than exact name: callers
    # pass either state keys (``L1A/foo.f90``) or bare overlay keys
    # (``L1A/foo``) — the original .f/.f90/.F90 suffix is not part of the
    # bare key, so an exact-name glob would never find the source.
    for candidate in src_root.rglob(f"{stem_p.stem}.*"):
        if candidate.stem == stem_p.stem and _is_fortran_src(candidate):
            return candidate
    return None


def _restore_overlay_stem(overlay_dir: Path, stem: str) -> bool:
    """Targeted restore of one stem: remove its .cpp/.h from the overlay and
    bring back the original Fortran source.

    This is the precise anti-contamination primitive: find_bad_apples changes
    the temporary PASS set between batches, and a .cpp applied by a previous
    batch must not stay behind (the SB-HEXA all-cpp bisect bug).  It replaces
    the whole-tree ``_restore_overlay_from_source`` with a per-stem removal,
    so only stems that actually left the converted set are touched — keeping
    every unchanged file's mtime intact for ninja incremental reuse.

    Returns True when a .cpp was actually removed (the stem had been C++).
    """
    cpp_dst = _find_cpp_destination(overlay_dir, stem)
    if cpp_dst is None:
        return False
    h_dst = cpp_dst.with_suffix('.h')
    cpp_dst.unlink(missing_ok=True)
    h_dst.unlink(missing_ok=True)

    # Restore the original Fortran file from MYSTRAN_ROOT/Source if it is
    # not already present (a plain `unlink` above leaves no .f behind).
    src_f = _find_source_in(MYSTRAN_ROOT / "Source", stem)
    if src_f is not None:
        dst_f = cpp_dst.with_suffix(src_f.suffix)
        if not dst_f.exists():
            shutil.copy2(src_f, dst_f)
    return True


def _overlay_cpp_stems(overlay_dir: Path) -> set[str]:
    """Stems currently holding a .cpp in the overlay Source/, as bare
    ``dir/name`` keys (suffix-agnostic — the original .f/.f90/.F90 spelling
    is not recoverable from the .cpp alone).

    Used as the fallback previous-converted set for the first build of a
    fresh run when no batch history exists (``prev_converted=None``): the
    overlay is the only record of what is currently C++.  A leftover .cpp
    that is NOT in the current pass_wip set must be restored to Fortran, or
    it contaminates every batch build.
    """
    source_root = overlay_dir / "Source"
    if not source_root.is_dir():
        return set()
    return {str(p.relative_to(source_root).with_suffix(''))
            for p in source_root.rglob('*.cpp')}


def _restore_overlay_from_source(overlay_dir: Path) -> None:
    """Restore overlay by re-copying all source files."""
    src_root = MYSTRAN_ROOT / "Source"
    dst_root = overlay_dir / "Source"
    if not dst_root.exists():
        return
    for cpp in dst_root.rglob('*.cpp'):
        cpp.unlink()
    for ext in ('*.f', '*.f90', '*.F90', '*.F03', '*.f95', '*.f03', '*.for'):
        for src_file in src_root.rglob(ext):
            rel = src_file.relative_to(src_root)
            dst = dst_root / rel
            if not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst)


# ── CMake build ──────────────────────────────────────────────

def _cmake_build(src_dir: Path, build_dir: Path, jobs: int, mode: str,
                 reconfigure: bool = False,
                 extra_fflags: str = '') -> tuple[bool, str]:
    """CMake configure + build. Returns (ok, output)."""
    # relwithdebinfo: -O2/-O3 + -g — 与 Release 同级的优化级别, 附带
    # 调试信息供 perf record 符号化 (timebench 火焰图/热点函数需要)。
    build_type = {"release": "Release", "debug": "Debug",
                  "relwithdebinfo": "RelWithDebInfo"}.get(mode, "Debug")
    build_out = build_dir / '_build'
    build_out.mkdir(parents=True, exist_ok=True)

    if reconfigure:
        cache = build_out / 'CMakeCache.txt'
        if cache.exists():
            cache.unlink()
        ninja = build_out / 'build.ninja'
        if ninja.exists():
            ninja.unlink()

    need_cmake = reconfigure or not (build_out / 'build.ninja').exists()
    cmake_out = ''
    if need_cmake:
        result = subprocess.run(
            ["cmake", "-G", "Ninja",
             "-S", str(src_dir), "-B", str(build_out),
             f"-DCMAKE_BUILD_TYPE={build_type}",
             "-DCMAKE_Fortran_FLAGS_RELEASE:STRING=-O3 -U NDEBUG",
             # Global (not a target option): the embedded BLAS/LAPACK is a
             # separate subproject, so only a global CMAKE_Fortran_FLAGS
             # reaches dgemv_/dtrsv_ — the routines a layout fix targets.
             *([f"-DCMAKE_Fortran_FLAGS={extra_fflags}"] if extra_fflags else []),
             "-DMYSTRAN_BLAS_LAPACK=EMBEDDED",
             "-DUSE_SUPERLU_MT=OFF",
             "-Denable_examples=OFF", "-Denable_tests=OFF"],
            capture_output=True, text=True)
        if result.returncode != 0:
            return False, f"CMake configure failed:\n{result.stderr}"
        cmake_out = result.stdout or ''

    build_result = subprocess.run(
        ["ninja", f"-j{jobs}"], cwd=build_out,
        capture_output=True, text=True)
    output = cmake_out + '\n' + (build_result.stdout or '')
    if build_result.returncode != 0:
        output += '\n' + (build_result.stderr or '')
        return False, output

    bin_dst = build_dir / 'bin'
    bin_dst.mkdir(parents=True, exist_ok=True)
    for candidate in [
        src_dir / "Binaries" / "mystran",
        build_out / "Binaries" / "mystran"
    ]:
        if candidate.exists():
            shutil.copy2(candidate, bin_dst / 'mystran')
            break
    return True, output


# ── Build entry points (API for edd_loop) ────────────────────

def _build_fort(build_dir: Path, jobs: int, fflags: str,
                clean: bool = False) -> tuple[bool, str]:
    """Pure Fortran build."""
    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    _setup_build_dir(build_dir)
    overlay_dir = _ensure_overlay(build_dir)
    return _cmake_build(overlay_dir, build_dir, jobs,
                        _infer_build_type(fflags),
                        reconfigure=True)


def _regenerate_makefiles(build_dir: Path, converted: set[str],
                           fflags: str, cxxflags: str) -> None:
    """Re-apply .cpp replacements in overlay and force CMake reconfigure."""
    cpp_candidates = build_dir / 'cpp_candidates'
    overlay_dir = build_dir / 'src_overlay'
    if not overlay_dir.exists() or not cpp_candidates.exists():
        return
    _info(f"Regenerating overlay for {len(converted)} converted stems ...")
    _link_cpp_candidates(overlay_dir, cpp_candidates)
    _restore_overlay_from_source(overlay_dir)
    for stem in converted:
        _apply_cpp_replacement(overlay_dir, stem, cpp_candidates)
    build_out = build_dir / '_build'
    cache = build_out / 'CMakeCache.txt'
    if cache.exists():
        cache.unlink()
    ninja = build_out / 'build.ninja'
    if ninja.exists():
        ninja.unlink()


def _build_mixed(build_dir: Path, f2c_state: dict, jobs: int,
                 fflags: str, cxxflags: str,
                 clean: bool, incremental: bool,
                 cpp_candidates_dir: Path | None = None,
                 prev_converted: set[str] | None = None,
                 extra_cxx_flags: str = '',
                 extra_fflags: str = '',
                 extra_blas_flags: str = DEFAULT_BLAS_FLAGS) -> tuple[bool, str]:
    """Mixed Fortran/C++ build with incremental overlay updates."""
    stem_status = f2c_state.get('stem_status', {})
    pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
    cpp_candidates = cpp_candidates_dir or (build_dir / 'cpp_candidates')

    if clean:
        if build_dir.exists():
            shutil.rmtree(build_dir)
        build_dir.mkdir(parents=True, exist_ok=True)
        _setup_build_dir(build_dir, cpp_candidates_dir=cpp_candidates_dir)
        overlay_dir = _ensure_overlay(build_dir, cpp_candidates,
                                      extra_cxx_flags, extra_blas_flags)
        for stem in pass_wip:
            _apply_cpp_replacement(overlay_dir, stem, cpp_candidates)
        return _cmake_build(overlay_dir, build_dir, jobs,
                            _infer_build_type(fflags),
                            reconfigure=True, extra_fflags=extra_fflags)

    build_dir.mkdir(parents=True, exist_ok=True)
    _setup_build_dir(build_dir, cpp_candidates_dir=cpp_candidates_dir)
    overlay_existed = (build_dir / 'src_overlay').exists()
    overlay_dir = _ensure_overlay(build_dir, cpp_candidates,
                                  extra_cxx_flags, extra_blas_flags)
    need_reconfigure = False

    # find_bad_apples changes the temporary PASS set between batches, but
    # this builder must make the overlay match the CURRENT pass_wip set,
    # not just add new .cpp files.  A .cpp applied by a previous batch must
    # not stay behind and contaminate later builds (the SB-HEXA all-cpp
    # bisect bug).  Instead of restoring the whole source tree (which
    # refreshes every file's mtime and defeats ninja's incremental build),
    # we target only the stems that LEFT the converted set: remove their
    # leftover .cpp/.h and bring back the original Fortran source.
    if prev_converted:
        removed = prev_converted - pass_wip
    else:
        # Fresh run with no recorded previous converted set (the all-cpp
        # probe converts EVERY stem, then never records it): the overlay
        # itself is the source of truth — any .cpp currently in it that is
        # NOT in pass_wip is a probe/batch leftover and must go back to
        # Fortran, or it stays C++ in every batch build and contaminates
        # the results (observed 2026-08-28: fresh --all-cpp — every batch
        # failed on unrelated TODO-stem compile errors, an innocent PASS
        # stem was misjudged a bad apple).  Bare ``dir/name`` keys keep the
        # diff format-consistent across the original .f/.f90/.F90/.f03
        # spellings.
        overlay_cpp = _overlay_cpp_stems(overlay_dir)
        pass_bare = {str(Path(k).with_suffix('')) for k in pass_wip}
        removed = overlay_cpp - pass_bare
    restored_stems = []
    for stem in sorted(removed):
        if _restore_overlay_stem(overlay_dir, stem):
            need_reconfigure = True
            restored_stems.append(stem)
    if restored_stems:
        # Screen shows only the count; the per-stem detail rides the build
        # output so it lands in the batch's bisect_logs/{seq}.log (and any
        # tee'd find_bad_apples.log), not spam the console on batch switches.
        _info(f"restored {len(restored_stems)} stems to Fortran")

    for stem in pass_wip:
        f_path = _find_source_path(overlay_dir, stem)
        cpp_dst = f_path.with_suffix('.cpp') if f_path is not None else None
        if cpp_dst is None:
            cpp_dst = _find_cpp_destination(overlay_dir, stem)
        if cpp_dst is None or not cpp_dst.exists():
            _apply_cpp_replacement(overlay_dir, stem, cpp_candidates)
            need_reconfigure = True

    restore_detail = ''.join(
        f"restored overlay stem to Fortran: {s}\n" for s in restored_stems)

    if incremental and not need_reconfigure:
        ok, output = _cmake_build(overlay_dir, build_dir, jobs,
                                  _infer_build_type(fflags),
                                  reconfigure=False)
        return ok, restore_detail + output

    ok, output = _cmake_build(overlay_dir, build_dir, jobs,
                              _infer_build_type(fflags),
                              reconfigure=True)
    return ok, restore_detail + output


# ── CLI ──────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Build MYSTRAN")
    parser.add_argument("-b", "--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    parser.add_argument("-j", "--jobs", type=int, default=cpu_count() or 4)
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--mode",
                    choices=["debug", "release", "relwithdebinfo"],
                    default="debug")
    parser.add_argument("--f2c-state", type=Path)
    parser.add_argument("--incremental", "-i", action="store_true")
    parser.add_argument("--cpp-candidates", type=Path, default=None,
                        help="cpp_candidates dir to symlink (default: "
                             "build_dir/cpp_candidates, or build_mystran/"
                             "cpp_candidates if it exists).  Used to build a "
                             "partial-conversion copy with only a subset of "
                             "stems as C++ (see edd-error-to-test skill: "
                             "single-stem attribution check).")
    parser.add_argument("--project-root", type=Path, default=None,
                        help="treat this directory as the project root, so "
                             "MYSTRAN sources come from <root>/benchmarks/"
                             "MYSTRAN and the runtime headers from <root>/src. "
                             "Required by an archived rebuild "
                             "(scripts_v2/rebuild_from_archive.py), where the "
                             "runtime must be the ARCHIVED src/ — without it "
                             "the include path silently points at this "
                             "checkout's src/, and the rebuilt binary is not "
                             "the one that was archived.")
    parser.add_argument("--extra-fflags", default="",
                        help="extra options for Fortran compilation, applied "
                             "GLOBALLY (CMAKE_Fortran_FLAGS).  Global, not a "
                             "target option, because the embedded BLAS/LAPACK "
                             "is a separate subproject: only a global flag "
                             "reaches dgemv_/dtrsv_, which is where the "
                             "code-layout effect was measured.")
    parser.add_argument("--extra-blas-flags", default=DEFAULT_BLAS_FLAGS,
                        help="extra options for the embedded BLAS/LAPACK "
                             "OBJECT libraries only (blas_obj/lapack_obj). "
                             "Scoped alternative to --extra-fflags, for "
                             "pinning just the routines that dominate the "
                             "code-layout effect (dgemv_/dtrsv_).")
    parser.add_argument("--extra-cxx-flags", default="",
                        help="extra options for the generated C++ TUs only "
                             "(language-guarded, so bundled C sources are "
                             "unaffected).  Used to A/B a code-layout fix: a "
                             "hot function's speed depends on its 64-byte "
                             "address phase (see "
                             "tests/perf/repro_code_alignment/), so "
                             "--extra-cxx-flags=-falign-functions=64 pins "
                             "every function to a known phase.")
    args = parser.parse_args()

    # Rebind the module-level roots BEFORE anything reads them, so an isolated
    # rebuild compiles against its own MYSTRAN sources and runtime.
    if args.project_root:
        global PROJECT_ROOT, MYSTRAN_ROOT, RUNTIME_DIR
        PROJECT_ROOT = args.project_root.resolve()
        MYSTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN"
        RUNTIME_DIR = PROJECT_ROOT / "src"
        _info(f"project root overridden -> {PROJECT_ROOT}")

    build_dir = args.build_dir.resolve()

    if args.f2c_state:
        if not args.f2c_state.exists():
            _err(f"f2c_state.json not found: {args.f2c_state}")
            sys.exit(1)
        state = json.loads(args.f2c_state.read_text())
        fflags, cxxflags = _get_flags(args.mode)
        ok, _ = _build_mixed(build_dir, state, args.jobs, fflags, cxxflags,
                             clean=args.clean, incremental=args.incremental,
                             cpp_candidates_dir=args.cpp_candidates,
                             extra_cxx_flags=args.extra_cxx_flags,
                             extra_fflags=args.extra_fflags,
                             extra_blas_flags=args.extra_blas_flags)
    else:
        fflags, _ = _get_flags(args.mode)
        ok, _ = _build_fort(build_dir, args.jobs, fflags, clean=args.clean)

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
