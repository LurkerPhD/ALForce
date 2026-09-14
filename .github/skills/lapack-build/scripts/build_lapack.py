#!/usr/bin/env python3
"""
LAPACK Unified Build Script — deepf2c benchmark corpus
======================================================
Builds Reference-LAPACK from source in two modes, mirroring the MYSTRAN /
NASTRAN-95 corpora so the same EDD loop drives it:

  * Pure Fortran (no --f2c-state)  → straight CMake + Ninja over benchmarks/lapack
  * Mixed F/C++  (--f2c-state)     → src_overlay: every stem marked PASS/WIP in
                                     the state table has its Fortran source
                                     replaced by the deepf2c-generated .cpp

Exports the same API surface as build_mystran.py so edd_loop can drive it:
  _build_fort, _build_mixed, _get_flags, _setup_build_dir,
  _regenerate_makefiles, BINARY_NAME, _ts, _reset_ts, _reset_step_ts

Usage:
    python3 build_lapack.py                                    # pure Fortran
    python3 build_lapack.py --f2c-state f2c_lapack.json        # mixed F/C++
    python3 build_lapack.py --clean

Why LAPACK is a separate corpus rather than a slice of MYSTRAN
-------------------------------------------------------------
MYSTRAN embeds Reference-LAPACK/BLAS as a *third-party* submodule and compiles
it with gfortran directly — those 2141 translation units are never handed to
deepf2c (verified: benchmarks/MYSTRAN's f2c_state source_dirs list 35 entries,
none of them lapack/BLAS; build_mystran's cpp_candidates holds 39 stems, none of
them BLAS).  So this corpus adds coverage that MYSTRAN/NASTRAN-95 do not: the
dense linear-algebra core (BLAS level 1/2/3, all four precisions, complex
arithmetic, the blocked/eigen/svd families), which the two existing corpora only
ever link against, never translate.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from os import cpu_count

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
LAPACK_ROOT = PROJECT_ROOT / "benchmarks" / "lapack"
RUNTIME_DIR = PROJECT_ROOT / "src"
DEFAULT_BUILD_DIR = PROJECT_ROOT / "build_lapack"

BINARY_NAME = 'lapack'   # no single executable; edd_loop only needs a name

# Pin every function to 64-byte alignment, matching the fixed global policy
# applied to the MYSTRAN/NASTRAN corpora (see build_mystran.DEFAULT_ALIGN_FLAGS
# for the measurement: a hot function's speed depends on its 64-byte address
# phase; same machine code, same data, only the link address moved -> cycles
# +31.5%).  Applied globally and generically — never per-file or per-target.
DEFAULT_ALIGN_FLAGS = '-falign-functions=64'

_C = {
    'green': '\033[32m', 'red': '\033[31m',
    'yellow': '\033[33m', 'cyan': '\033[36m',
    'bold': '\033[1m', 'reset': '\033[0m',
}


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
        global _STEP_TS
        now = time.monotonic()
        step = step_override if step_override is not None else now - _STEP_TS
        _STEP_TS = now
        return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({now - _START_TS:.1f})]"

    def _reset_ts() -> None:
        global _START_TS, _STEP_TS
        _START_TS = _STEP_TS = time.monotonic()

    def _reset_step_ts() -> None:
        global _STEP_TS
        _STEP_TS = time.monotonic()


def _info(msg: str) -> None:
    print(f"{_C['cyan']}{_ts()} {msg}{_C['reset']}", flush=True)


def _warn(msg: str) -> None:
    print(f"{_C['yellow']}{_ts()} WARN: {msg}{_C['reset']}", flush=True)


def _ok(msg: str) -> None:
    print(f"{_C['green']}{_ts()} {msg}{_C['reset']}", flush=True)


def _err(msg: str) -> None:
    print(f"{_C['red']}{_ts()} ERROR: {msg}{_C['reset']}", flush=True)


def _get_flags(mode: str) -> tuple[str, str]:
    """``(fflags, cxxflags)`` for *mode* — same shape as build_mystran."""
    if mode == 'debug':
        return '-O0 -g -fcheck=bounds', '-O0 -g'
    return ('-O2 -fno-automatic', '-O2')

def _infer_build_type(fflags: str) -> str:
    return 'Debug' if '-O0' in fflags else 'Release'


def _is_fortran_src(p: Path) -> bool:
    return p.suffix.lower() in ('.f', '.f90', '.f95', '.f03', '.f08', '.for')


# ── Build dir / overlay ───────────────────────────────────────

def _setup_build_dir(build_dir: Path,
                     cpp_candidates_dir: Path | None = None) -> None:
    build_dir.mkdir(parents=True, exist_ok=True)
    if cpp_candidates_dir is not None:
        (build_dir / 'cpp_candidates').mkdir(parents=True, exist_ok=True)


def _link_cpp_candidates(overlay_dir: Path, cpp_candidates: Path) -> None:
    dst = overlay_dir / 'cpp_candidates'
    if dst.is_symlink() or dst.exists():
        return
    try:
        dst.symlink_to(cpp_candidates.resolve())
    except OSError:
        shutil.copytree(cpp_candidates, dst, dirs_exist_ok=True)


_F2C_BLOCK_BEGIN = '# ── deepf2c mixed-build overlay (managed block) ──'
_F2C_BLOCK_END = '# ── end deepf2c overlay ──'


def _strip_managed_block(text: str) -> str:
    """Return *text* with this tool's managed block removed (idempotent).

    The overlay is re-created on every ``_build_mixed`` call (the PASS set
    changes between EDD batches), so writing the block must not accumulate
    copies — and a duplicated ``add_library`` is a hard configure error
    ("target already exists").  Removal happens before every write, so the
    result depends only on the current inputs, never on how many times the
    tool has run.
    """
    while _F2C_BLOCK_BEGIN in text and _F2C_BLOCK_END in text:
        head, _, rest = text.partition(_F2C_BLOCK_BEGIN)
        _, _, tail = rest.partition(_F2C_BLOCK_END)
        text = head + tail
    return text


def _filter_fortran_source_lists(cmake_path: Path, replaced: set[str]) -> int:
    """Remove replaced sources from CMake's Fortran source lists.

    **Token-level, not line-level.**  LAPACK writes these as

        set(ALLAUX ilaenv.f ilaenv2stage.f ieeeck.f ...)

    — many file names per line, spread over continuation lines.  A line-level
    filter that expects one file name per line matches nothing at all, which is
    exactly the bug this replaces: the overlay swapped ``ilaenv.f`` for
    ``ilaenv.cpp`` and CMake then failed with "Cannot find source file:
    ilaenv.f".  Filtering per whitespace-separated token drops the entry
    wherever it appears and leaves the list's structure intact.

    Only tokens that look like a Fortran source path are considered, so
    ``set(ALLAUX`` and continuation indentation are never touched.
    """
    text = _strip_managed_block(cmake_path.read_text())
    out_lines, dropped = [], 0
    for line in text.splitlines(keepends=True):
        eol = '\n' if line.endswith('\n') else ''
        body = line[:-1] if eol else line
        pieces, kept = body.split(' '), []
        for piece in pieces:
            stem = piece.strip()
            if (stem and _is_fortran_src(Path(stem))
                    and Path(stem).stem.lower() in replaced):
                dropped += 1
                continue
            kept.append(piece)
        out_lines.append(' '.join(kept) + eol)
    cmake_path.write_text(''.join(out_lines))
    return dropped


def _enable_cxx_in_cmake(overlay_dir: Path,
                         extra_cxx_flags: str = DEFAULT_ALIGN_FLAGS) -> None:
    """Teach the LAPACK CMake tree to also compile the generated .cpp files.

    ``SRC/CMakeLists.txt`` names its sources explicitly (ALLAUX / SLASRC /
    DLASRC / ZLASRC ...), so replacing ``foo.f`` with ``foo.cpp`` in the overlay
    leaves those lists pointing at files that no longer exist.  The replaced
    entries are therefore filtered out of every Fortran source list and the
    generated C++ is added back as its own object library.

    The globbing + object-library definition lives **only in SRC/**, not in the
    top-level file: an ``add_library`` target name is global to a CMake project,
    so defining ``f2c_generated`` in both places is a hard configure error
    ("another target with the same name already exists") — which is exactly
    what this did before.  The top level only needs ``enable_language(CXX)``.
    """
    cmake = overlay_dir / 'CMakeLists.txt'
    text = cmake.read_text()
    if 'enable_language(CXX)' not in text:
        # Enabled immediately AFTER `project()`, unconditionally.
        #
        # Two traps, both measured:
        #  * Replacing the first `enable_language(Fortran)` is wrong — that
        #    occurrence sits inside `if(BLAS_LIBRARIES)`, so C++ was enabled
        #    only when the caller supplied their own BLAS.  This corpus builds
        #    with the bundled reference BLAS, so CXX was never enabled and
        #    CMake failed with "cannot determine linker language for target:
        #    f2c_generated".
        #  * Appending it at the END of the file is also wrong — `project(...)`
        #    at line 3 seals the language set, and a late enable_language
        #    leaves CMAKE_CXX_COMPILE_OBJECT unset ("Error required internal
        #    CMake variable not set").
        # After `project()` is the one placement that is both unconditional and
        # early enough; it applies to every add_subdirectory that follows.
        marker = 'project(LAPACK C)'
        if marker in text:
            text = text.replace(
                marker,
                marker + '\n\n# ── deepf2c overlay: enable C++ for the generated '
                'sources ──\nenable_language(CXX)', 1)
        else:
            # Wording drifted: put it as early as is still safe rather than
            # silently emitting a tree that cannot configure.
            text = 'enable_language(CXX)\n' + text
        cmake.write_text(text)

    src_cmake = overlay_dir / 'SRC' / 'CMakeLists.txt'
    if not src_cmake.exists():
        return

    runtime_include = str(RUNTIME_DIR).replace('\\', '/')
    block = (
        f'{_F2C_BLOCK_BEGIN}\n'
        '# Added by .github/skills/lapack-build/scripts/build_lapack.py.\n'
        '# Every .f/.F source the overlay replaced with a .cpp was removed from\n'
        '# the Fortran source lists above (CMake fails on a missing file), and\n'
        '# the generated C++ is globbed back in here.\n'
        'file(GLOB_RECURSE _F2C_CPP "${CMAKE_CURRENT_SOURCE_DIR}/*.cpp")\n'
        'if(_F2C_CPP)\n'
        '  add_library(f2c_generated OBJECT ${_F2C_CPP})\n'
        f'  target_include_directories(f2c_generated PRIVATE "{runtime_include}")\n'
        '  target_compile_definitions(f2c_generated PRIVATE\n'
        '    F2C_COMPILER_GFORTRAN= F2C_ABI_GFORTRAN= F2C_FC_GFORTRAN=)\n'
    )
    if extra_cxx_flags:
        block += (
            '  target_compile_options(f2c_generated PRIVATE\n'
            f'    $<$<COMPILE_LANGUAGE:CXX>:{extra_cxx_flags}>)\n')
    block += 'endif()\n' + _F2C_BLOCK_END

    # Filter first, then append: the filter needs the block gone from its own
    # input so a re-run cannot strip the same entry twice, and the append must
    # happen after filtering so the block's own glob is not filtered.
    replaced = _overlay_cpp_stems(overlay_dir)
    if replaced:
        dropped = _filter_fortran_source_lists(src_cmake, replaced)
        if dropped:
            _info(f"overlay: dropped {dropped} replaced Fortran entry(s) "
                  f"from SRC/CMakeLists.txt")
    _append_managed_block(src_cmake, block)


def _append_managed_block(path: Path, block: str) -> None:
    """Append the managed block to *path* with any prior copy removed."""
    text = _strip_managed_block(path.read_text())
    path.write_text(text.rstrip() + '\n\n' + block + '\n')


def _ensure_overlay(build_dir: Path,
                    cpp_candidates: Path | None = None,
                    extra_cxx_flags: str = DEFAULT_ALIGN_FLAGS) -> Path:
    overlay_dir = build_dir / 'src_overlay'
    if not overlay_dir.exists():
        _info("Creating source overlay (first time)...")
        shutil.copytree(LAPACK_ROOT, overlay_dir,
                        ignore=shutil.ignore_patterns('.git', '.git*',
                                                      'build*', 'cpp_candidates'))
    if cpp_candidates:
        _link_cpp_candidates(overlay_dir, cpp_candidates)
    _enable_cxx_in_cmake(overlay_dir, extra_cxx_flags)
    return overlay_dir


def _overlay_cpp_stems(overlay_dir: Path) -> set[str]:
    """Bare stem names (``foo``) of every .cpp currently in the overlay."""
    out: set[str] = set()
    for base in ('SRC', 'BLAS/SRC'):
        d = overlay_dir / base
        if not d.is_dir():
            continue
        for p in d.rglob('*.cpp'):
            out.add(p.stem.lower())
    return out


def _find_source_path(overlay_dir: Path, stem: str) -> Path | None:
    """Locate *stem*'s Fortran source in the overlay (basename match)."""
    want = Path(stem).stem.lower()
    for base in ('SRC', 'BLAS/SRC', 'INSTALL', 'TESTING'):
        d = overlay_dir / base
        if not d.is_dir():
            continue
        for p in d.rglob('*'):
            if p.is_file() and _is_fortran_src(p) and p.stem.lower() == want:
                return p
    return None


def _find_cpp_destination(overlay_dir: Path, stem: str) -> Path | None:
    want = Path(stem).stem.lower()
    for base in ('SRC', 'BLAS/SRC'):
        d = overlay_dir / base
        if not d.is_dir():
            continue
        for p in d.rglob('*.cpp'):
            if p.stem.lower() == want:
                return p
    return None


def _find_cpp_in_candidates(cpp_candidates: Path, stem: str) -> Path | None:
    want = Path(stem).stem.lower()
    if not cpp_candidates.is_dir():
        return None
    for p in cpp_candidates.rglob('*.cpp'):
        if p.stem.lower() == want:
            return p
    return None


def _apply_cpp_replacement(overlay_dir: Path, stem: str,
                           cpp_candidates: Path) -> bool:
    """Replace *stem*'s Fortran source in the overlay with its .cpp.

    The generated ``.h`` sibling is copied alongside the ``.cpp``: deepf2c
    emits a per-unit header next to each translation unit and the .cpp does
    ``#include "foo.h"``.  Copying only the .cpp leaves that include
    unresolvable ("fatal error: foo.h: No such file or directory") — the
    compiler does not look in the cpp_candidates directory.
    """
    src = _find_cpp_in_candidates(cpp_candidates, stem)
    if src is None:
        return False
    f_path = _find_source_path(overlay_dir, stem)
    if f_path is None:
        f_path = _find_cpp_destination(overlay_dir, stem)
        if f_path is None:
            return False
    dst = f_path.with_suffix('.cpp')
    if dst.exists() and dst != src:
        dst.unlink()
    shutil.copy2(src, dst)
    h_src = src.with_suffix('.h')
    if h_src.exists():
        shutil.copy2(h_src, dst.with_suffix('.h'))
    if f_path.exists() and _is_fortran_src(f_path) and f_path != dst:
        f_path.unlink()
    return True


def _restore_overlay_stem(overlay_dir: Path, stem: str) -> bool:
    """Bring *stem* back to its Fortran source (leave the PASS set).

    Mirrors build_mystran._restore_overlay_stem, which the SB-HEXA all-cpp
    bisect bug made necessary: a .cpp applied by an earlier batch must not
    linger in the overlay once the stem leaves the converted set, or it keeps
    building as C++ in every later batch and contaminates the comparison.
    """
    cpp = _find_cpp_destination(overlay_dir, stem)
    if cpp is None:
        return False
    # Remove the generated header too.  deepf2c emits `foo.cpp` + `foo.h` as a
    # pair; restoring only the .cpp leaves an orphan `foo.h` in the overlay that
    # no source includes any more.  It is harmless for *this* build but it makes
    # the overlay disagree with the state table, so a later inspection (or a
    # glob-based CMake change) sees a converted stem that is not in the PASS set.
    cpp.with_suffix('.h').unlink(missing_ok=True)
    want = cpp.stem.lower()
    for base in ('SRC', 'BLAS/SRC', 'INSTALL'):
        d = overlay_dir / base
        if not d.is_dir():
            continue
        for p in d.rglob('*'):
            if p.is_file() and _is_fortran_src(p) and p.stem.lower() == want:
                cpp.unlink()
                return True
    # No Fortran sibling in the overlay — restore from the pristine tree.
    stem_path, _, name = stem.partition('/')
    for base in ('SRC', 'BLAS/SRC', 'INSTALL'):
        cand = LAPACK_ROOT / base / Path(stem).name
        if cand.exists():
            cpp.unlink()
            return True
        for p in (LAPACK_ROOT / base).rglob('*'):
            if p.is_file() and _is_fortran_src(p) and p.stem.lower() == want:
                cpp.unlink()
                return True
    return False


def _cmake_build(src_dir: Path, build_dir: Path, jobs: int,
                 build_type: str, reconfigure: bool = False,
                 extra_fflags: str = '') -> tuple[bool, str]:
    """Configure (if needed) and build.  Returns ``(ok, output)``."""
    cache = build_dir / 'CMakeCache.txt'
    if reconfigure or not cache.exists():
        cmd = [
            'cmake', '-S', str(src_dir), '-B', str(build_dir), '-G', 'Ninja',
            f'-DCMAKE_BUILD_TYPE={build_type}',
            '-DBUILD_TESTING=ON',
            '-DBUILD_SHARED_LIBS=OFF',
            '-DLAPACKE=OFF',
            '-DCBLAS=OFF',
            # Per-file compile flags, exported for the conversion config.
            #
            # LAPACK does not compile its sources with one uniform command:
            # measured from the generated file, there are 4 distinct flag sets,
            # the meaningful split being `-fdefault-integer-8` (ILP64) or not
            # (LP64).  3489 files carry ILP64 and 3489 do not — but every ILP64
            # entry points at a build-generated `*_64.f` MIRROR of a source-tree
            # file, so the source tree itself is uniformly LP64 and the
            # conversion needs exactly one flag set.  Exporting the database is
            # what makes that checkable rather than assumed; without it,
            # "LAPACK has ILP64 targets" reads as "the corpus needs per-file
            # -i8", which would be wrong.
            '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON',
        ]
        if extra_fflags:
            cmd.append(f'-DCMAKE_Fortran_FLAGS={extra_fflags}')
        _info(f"cmake configure ({build_type}) ...")
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            return False, proc.stdout + proc.stderr

    cmd = ['cmake', '--build', str(build_dir), '-j', str(jobs)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    return proc.returncode == 0, proc.stdout + proc.stderr


def _build_fort(build_dir: Path, jobs: int, fflags: str,
                clean: bool = False, extra_fflags: str = '') -> tuple[bool, str]:
    """Pure-Fortran build (the origin/reference side)."""
    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    return _cmake_build(LAPACK_ROOT, build_dir, jobs,
                        _infer_build_type(fflags), reconfigure=True,
                        extra_fflags=extra_fflags)


def _regenerate_makefiles(build_dir: Path, converted: set[str],
                          jobs: int, fflags: str) -> None:
    """Hook edd_loop calls when the converted set changes (no-op here).

    MYSTRAN needed this to re-run CMake after the overlay gained .cpp files;
    LAPACK's overlay is regenerated wholesale on each _build_mixed call, so
    the reconfigure happens there.
    """
    return None


def _build_mixed(build_dir: Path, f2c_state: dict, jobs: int,
                 fflags: str, cxxflags: str,
                 clean: bool, incremental: bool,
                 cpp_candidates_dir: Path | None = None,
                 prev_converted: set[str] | None = None,
                 extra_cxx_flags: str = DEFAULT_ALIGN_FLAGS,
                 extra_fflags: str = '') -> tuple[bool, str]:
    """Mixed Fortran/C++ build with incremental overlay updates."""
    stem_status = f2c_state.get('stem_status', {})
    pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
    cpp_candidates = cpp_candidates_dir or (build_dir / 'cpp_candidates')

    if clean and build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    _setup_build_dir(build_dir, cpp_candidates_dir=cpp_candidates_dir)

    overlay_dir = _ensure_overlay(build_dir, cpp_candidates, extra_cxx_flags)

    restored: list[str] = []
    if prev_converted:
        removed = prev_converted - pass_wip
    else:
        overlay_cpp = _overlay_cpp_stems(overlay_dir)
        pass_bare = {Path(k).stem.lower() for k in pass_wip}
        removed = overlay_cpp - pass_bare
    for stem in sorted(removed):
        if _restore_overlay_stem(overlay_dir, stem):
            restored.append(stem)
    if restored:
        _info(f"restored {len(restored)} stem(s) to Fortran")

    applied = 0
    for stem in sorted(pass_wip):
        if _apply_cpp_replacement(overlay_dir, stem, cpp_candidates):
            applied += 1
    _info(f"overlay: {applied}/{len(pass_wip)} converted stem(s) as C++")

    # The Fortran source lists must be re-filtered after the overlay changed.
    _enable_cxx_in_cmake(overlay_dir, extra_cxx_flags)

    ok, output = _cmake_build(overlay_dir, build_dir, jobs,
                              _infer_build_type(fflags), reconfigure=True,
                              extra_fflags=extra_fflags)
    return ok, output


def main() -> int:
    ap = argparse.ArgumentParser(description="Build Reference-LAPACK")
    ap.add_argument("-b", "--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    ap.add_argument("-j", "--jobs", type=int, default=cpu_count() or 4)
    ap.add_argument("--f2c-state", type=Path, default=None,
                    help="f2c_state.json — enables the mixed Fortran/C++ build")
    ap.add_argument("--cpp-candidates", type=Path, default=None,
                    help="directory of generated .cpp (default: <build-dir>/cpp_candidates)")
    ap.add_argument("--mode", choices=('release', 'debug'), default='release')
    ap.add_argument("--clean", action='store_true')
    ap.add_argument("--incremental", action='store_true')
    ap.add_argument("--extra-cxx-flags", type=str, default=DEFAULT_ALIGN_FLAGS)
    ap.add_argument("--extra-fflags", type=str, default='')
    args = ap.parse_args()

    fflags, cxxflags = _get_flags(args.mode)

    if args.f2c_state:
        state = json.loads(Path(args.f2c_state).read_text())
        ok, output = _build_mixed(
            args.build_dir, state, args.jobs, fflags, cxxflags,
            args.clean, args.incremental,
            cpp_candidates_dir=args.cpp_candidates,
            extra_cxx_flags=args.extra_cxx_flags,
            extra_fflags=args.extra_fflags)
    else:
        ok, output = _build_fort(args.build_dir, args.jobs, fflags,
                                 args.clean, args.extra_fflags)

    if not ok:
        _err("build FAILED")
        print(output[-4000:])
        return 1
    _ok("build OK")
    return 0


# ── EDD benchmark hooks ───────────────────────────────────────
# This corpus is SELF-VERIFYING, which changes three of the four hook slots.
# Each driver computes its own residuals and prints a verdict, so there is no
# golden file to store and nothing for a `--baseline` to point at; and the run
# target is the built tree (the suite drives its own CTest registration), not
# a single executable.  Declaring that here keeps EDD corpus-agnostic — see
# edd/bench_hooks.py for the contract and the default (golden-file) shape.

_ORIGIN_STAMP = 'self_verifying.origin'   # marker: the reference build ran green


def bench_argv(env):
    """The suite runs in a built tree, not on one executable.

    ``-x`` receives that tree; the suite discovers its own registrations.
    No ``--baseline``: there is no golden to compare against — each driver
    already checks itself, so a baseline flag would be meaningless rather
    than merely ignored.
    """
    target = env.build_dir if env.build_dir is not None else env.exe
    return ['-x', str(target), '--timeout', str(env.timeout)]


def bench_origin_ready(env):
    """The origin here is a recorded green reference run, not stored output."""
    return (env.origin_dir / _ORIGIN_STAMP).is_file()


def bench_save_origin(env):
    """Record that the pure-Fortran reference build ran green.

    There is no golden to copy: the suite's own verdict IS the reference
    (measured on the pure-Fortran build: 215/215 CTest, 0 numerical / 0 other
    errors across 5,444,421 LAPACK and 315,872 BLAS checks).  A run that did
    NOT come back green must record nothing — returning a count for a failed
    run would hand the EDD loop an origin that silently misjudges every
    later batch, which is exactly the failure the golden corpora avoid by
    storing nothing when the run is unclean.
    """
    if not env.ok:
        return 0
    env.origin_dir.mkdir(parents=True, exist_ok=True)
    (env.origin_dir / _ORIGIN_STAMP).write_text(
        'reference (pure-Fortran) build reported a clean run\n')
    return 1


if __name__ == '__main__':
    sys.exit(main())
