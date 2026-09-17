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
import re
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

# The CMake-cache rules live with the rest of the project's CMake knowledge
# (``src/cmake_build.py``), not in this corpus's driver: what makes a cache
# unreusable is CMake's contract, and edd_loop drives every corpus over one
# build dir the same way.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.cmake_build import CACHE_NAME, discard_foreign_caches  # noqa: E402

# So do the CMake *source-name* rules (``src/cmake_sources.py``): which files
# name a converted source, and how the overlay respells it.  This driver keeps
# its own names for them, under which the rest of this file and the overlay
# tests call them.
from src.cmake_sources import (  # noqa: E402
    cmake_files_naming_sources as _cmake_files_naming_sources,
    ensure_cxx_enabled as _ensure_cxx_enabled,
    ensure_runtime_include as _ensure_runtime_include,
    is_fortran_source as _is_fortran_src,
    rewrite_fortran_sources as _rewrite_fortran_sources,
)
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


# ``_is_fortran_src`` is ``src.cmake_sources.is_fortran_source``, imported above
# and re-exported under this module's name: what counts as a Fortran source is
# one answer for the whole project (``src.pipeline_utils.is_fortran_file``, the
# pipeline's own classifier), and the overlay tests reach for it here.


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

# A Fortran source file named in a CMake file: a relative path (possibly
# ``../INSTALL/x.f``) ending in a Fortran extension, not preceded by a word
# character or ``.``/``-`` so ``myfunc.f`` inside a longer token is not
# mistaken for a file.  The lookahead keeps it from matching a prefix of a
# longer name.
_F_SOURCE_TOKEN = re.compile(
    r'(?<![\w./-])(?P<name>(?:\.\./)*[A-Za-z0-9_][A-Za-z0-9_./+-]*)'
    r'\.(?P<ext>f90|F90|f95|F95|f03|F03|f08|F08|f77|F77|for|FOR|f|F)'
    r'(?=$|[\s)])')

# Per-overlay memo of _overlay_search_dirs / _stem_index (see those
# functions).  Keyed by the resolved overlay path; the file and directory
# sets are stable within one build.
_SEARCH_DIRS_CACHE: dict[str, list[Path]] = {}
_STEM_INDEX_CACHE: dict[str, dict[str, Path]] = {}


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


def _overlay_cmake(overlay_dir: Path) -> None:
    """Enable C++ and expose the runtime headers in the overlay's build.

    The generated .cpp ``#include "runtime/common.h"`` and per-unit headers
    relative to the source tree, so both roots must be on the C++ include
    path, and the same ``F2C_*`` defines must be visible to every target that
    now compiles C++.

    The block is inserted immediately AFTER ``project()``, not appended:
    ``include_directories`` and ``add_compile_definitions`` are DIRECTORY
    properties that apply only to subdirectories added *after* them.  An
    appended block sits below ``add_subdirectory(BLAS)`` and friends, so
    BLAS/SRC and every other subproject compiled without the include path and
    failed with ``fatal error: runtime/common.h: No such file or directory``.

    The conversion output directory is on the include path as well, and it
    must be: deepf2c writes a dependency's header to the path derived from
    the source tree (``BLAS/SRC/sspmv.f`` -> ``#include "SRC/sspmv.h"``,
    because the immediate parent's NAME is what ``build_stem_map`` uses), and
    those headers live under ``cpp_candidates/<that-path>``.  The overlay
    only holds the headers of stems currently applied, so a file that
    includes a not-yet-applied stem resolves only through the candidates
    directory.
    """
    top = overlay_dir / 'CMakeLists.txt'
    runtime_include = str(RUNTIME_DIR).replace('\\', '/')
    overlay_include = str(overlay_dir).replace('\\', '/')
    candidates = overlay_dir / 'cpp_candidates'
    cand_include = (str(candidates.resolve()).replace('\\', '/')
                    if candidates.exists() else '')
    includes = f'"{runtime_include}" "{overlay_include}"'
    if cand_include:
        includes += f' "{cand_include}"'
    block = (
        f'{_F2C_BLOCK_BEGIN}\n'
        '# Added by .github/skills/lapack-build/scripts/build_lapack.py.\n'
        '# The overlay swapped some .f sources for the converted .cpp; those\n'
        '# translation units need the deepf2c runtime headers and defines.\n'
        f'include_directories({includes})\n'
        'add_compile_definitions(F2C_COMPILER_GFORTRAN F2C_ABI_GFORTRAN '
        'F2C_FC_GFORTRAN)\n'
        + _F2C_BLOCK_END
    )
    text = _strip_managed_block(top.read_text())
    m = re.search(r'^[ \t]*project\s*\([^)]*\)', text, re.MULTILINE)
    if m:
        # After project(), and after any enable_language(CXX) the step above
        # just placed there, so the properties precede every add_subdirectory.
        tail = text[m.end():]
        marker = 'enable_language(CXX)'
        if marker in tail.split('\n\n')[0]:
            cut = text.index(marker, m.end()) + len(marker)
        else:
            cut = m.end()
        text = text[:cut] + '\n\n' + block + text[cut:]
    else:
        # No project() to anchor to; appending is the only option and the file
        # is the project root in practice.
        text = text.rstrip() + '\n\n' + block + '\n'
    top.write_text(text)
    _ensure_cxx_enabled(top)


def _adopt_converted_64_sources(overlay_dir: Path) -> int:
    """Point the extended-API generator at converted ``_64`` sources.

    ``generate_suffixed_sources`` derives ``<name>_64.f`` from each base
    source by copying and suffixing it, and refuses any input whose extension
    is not Fortran.  When the base source has itself been converted
    (``test_wq_rwork.f`` -> ``test_wq_rwork.cpp``) nothing is derived, the
    target's ``sources_64`` comes back empty, and configure fails with
    "No SOURCES given to target: test_wq_zrwork_64".

    The converted ``_64`` twin already exists in the conversion output
    (``cpp_candidates/<target>_64_sources/<name>_64.cpp``; ``cpp_candidates``
    is symlinked into the overlay, so it is reachable from the CMake file),
    so the generator adopts it instead of deriving it.
    """
    helper = overlay_dir / 'CMAKE' / 'ExtendedAPIHelpers.cmake'
    if not helper.is_file():
        return 0
    block = (
        f'{_F2C_BLOCK_BEGIN}\n'
        '# Added by .github/skills/lapack-build/scripts/build_lapack.py.\n'
        '# A base source the overlay converted to .cpp has no Fortran input\n'
        '# left for the suffix generator; its converted _64 twin is adopted\n'
        '# from the conversion output instead of being derived.\n'
        'function(generate_64bit_suffixed_sources target source_list '
        'generated_sources)\n'
        '  set(_out)\n'
        '  set(_for_fortran)\n'
        '  foreach(_src IN LISTS ${source_list})\n'
        '    get_filename_component(_name "${_src}" NAME_WLE)\n'
        '    get_filename_component(_ext "${_src}" EXT)\n'
        '    if(_ext STREQUAL ".cpp")\n'
        '      # The conversion roots its output at the BUILD tree, so a\n'
        '      # directory CMake generates into <build>/SRC/<target>_64_sources\n'
        '      # is mirrored at cpp_candidates/SRC/<target>_64_sources: the twin\n'
        '      # carries the same path below cpp_candidates that THIS CMake file\n'
        '      # carries below the source root.  So find the cpp_candidates root\n'
        '      # by walking up — the overlay places it at the top of the tree —\n'
        '      # and re-attach this file\'s own relative path.  Looking beside\n'
        '      # the CMake file instead finds nothing for a subdirectory\n'
        '      # (SRC/lapack_64_sources is not cpp_candidates/lapack_64_sources),\n'
        '      # and a miss is silent: the source is neither adopted nor derived,\n'
        '      # so it vanishes from the target and the build dies far away as\n'
        '      # an undefined reference to the _64 symbol.\n'
        '      set(_ccroot "")\n'
        '      set(_dir "${CMAKE_CURRENT_SOURCE_DIR}")\n'
        '      while(NOT _ccroot)\n'
        '        if(EXISTS "${_dir}/cpp_candidates")\n'
        '          set(_ccroot "${_dir}/cpp_candidates")\n'
        '        else()\n'
        '          get_filename_component(_parent "${_dir}" DIRECTORY)\n'
        '          if(_parent STREQUAL _dir)\n'
        '            break()\n'
        '          endif()\n'
        '          set(_dir "${_parent}")\n'
        '        endif()\n'
        '      endwhile()\n'
        '      set(_twin "")\n'
        '      if(_ccroot)\n'
        '        file(RELATIVE_PATH _reldir "${_dir}" '
        '"${CMAKE_CURRENT_SOURCE_DIR}")\n'
        '        set(_cand "${_ccroot}/${_reldir}/${target}_64_sources/'
        '${_name}_64.cpp")\n'
        '        if(EXISTS "${_cand}")\n'
        '          set(_twin "${_cand}")\n'
        '        endif()\n'
        '      endif()\n'
        '      if(_twin)\n'
        '        list(APPEND _out "${_twin}")\n'
        '      endif()\n'
        '    else()\n'
        '      list(APPEND _for_fortran "${_src}")\n'
        '    endif()\n'
        '  endforeach()\n'
        '  if(_for_fortran)\n'
        '    # The original signature is unchanged, so any further arguments\n'
        '    # (NO_STRING_REPLACEMENTS, SYMBOL_ALLOWLIST, ...) are what the\n'
        '    # caller passed past the three named ones — forwarded verbatim\n'
        '    # rather than re-parsed here, so the delegated call cannot drift\n'
        '    # from what the corpus asked for.\n'
        '    _generate_64bit_suffixed_sources("${target}" _for_fortran\n'
        '      _derived ${ARGN})\n'
        '    list(APPEND _out ${_derived})\n'
        '  endif()\n'
        '  set(${generated_sources} ${_out} PARENT_SCOPE)\n'
        'endfunction()\n'
        + _F2C_BLOCK_END
    )
    # The original is renamed so the override can delegate to it.
    text = _strip_managed_block(helper.read_text())
    if '_generate_64bit_suffixed_sources' not in text:
        text = text.replace(
            'function(generate_64bit_suffixed_sources',
            'function(_generate_64bit_suffixed_sources')
    helper.write_text(text.rstrip() + '\n\n' + block + '\n')
    return 1


def _enable_cxx_in_cmake(overlay_dir: Path,
                         extra_cxx_flags: str = DEFAULT_ALIGN_FLAGS) -> None:
    """Make the LAPACK CMake tree build the overlay's converted sources.

    Every ``CMakeLists.txt`` in the overlay that names a Fortran source is
    rewritten so the converted ``.cpp`` is named instead (see
    :func:`src.cmake_sources.rewrite_fortran_sources`).  Missing this for ONE
    file is fatal for the whole project: replacing ``ilaver.f`` but leaving
    ``INSTALL/CMakeLists.txt`` naming it made CMake fail at configure time
    with "Cannot find source file: ilaver.f", so *every* build failed
    identically — which is what made ``find_bad_apples --all-cpp`` bisect
    6556 stems down to single files, all failing on the same unrelated error,
    and mislabel innocent stems as bad apples.

    ``LAPACK_ROOT`` is handed over as the pristine corpus: a token whose file
    the overlay has lost entirely is resolved against it (see
    ``_restore_pristine_into``).  It moves with the suite's monkeypatched
    corpus, which is the tree the overlay was copied from.
    """
    _overlay_cmake(overlay_dir)
    _adopt_converted_64_sources(overlay_dir)
    total = 0
    for cmake in _cmake_files_naming_sources(overlay_dir):
        # A subdirectory can be its own `project(... <langs>)` (INSTALL is
        # `project(TIMING Fortran)`); it needs C++ enabled for itself.
        _ensure_cxx_enabled(cmake)
        total += _rewrite_fortran_sources(cmake, LAPACK_ROOT)
        # The runtime include path, for the reason `ensure_runtime_include`
        # documents: LAPACK probes INSTALL with a try_compile that configures
        # it as a top-level project, so the root's include_directories are not
        # in scope there.
        #
        # Called UNCONDITIONALLY, for two separate traps.  The function strips
        # its own block and re-adds it only when the file names a conversion,
        # so gating the call on that predicate would mean a file that STOPS
        # naming one never gets the block removed — the rewrite is
        # bidirectional, so that really happens.  And the predicate must be
        # asked of the FILE rather than of the rewrite's return value: the
        # rewrite is idempotent, so on a re-run over a persistent overlay it
        # reports 0 for a file that already names its `.cpp`, and the path
        # would never be added at all.
        _ensure_runtime_include(cmake, RUNTIME_DIR, [overlay_dir])
    if total:
        _info(f"overlay: {total} Fortran source reference(s) point at their "
              f"converted .cpp")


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
    """State KEYS (``TESTING/LIN/chkxer.f``) of every .cpp in the overlay.

    Walked over the WHOLE overlay, not a fixed ('SRC', 'BLAS/SRC') pair: the
    conversion is corpus-wide, so .cpp land in INSTALL/ and TESTING/ as well,
    and a stem missing from this set is a stem the CMake filter below will not
    remove — leaving ``add_executable(... ilaver.f ...)`` pointing at a file
    the overlay deleted and failing configure for the whole project.

    **Keys, not bare names.**  The caller feeds these to
    :func:`_restore_overlay_stem`, which resolves by key.  Returning
    ``{p.stem.lower()}`` collapsed every homonym to one name: LAPACK has 18
    ``chkxer_64.f`` (one per ``x*_64_sources`` group), so
    ``_find_cpp_destination(overlay, 'chkxer_64')`` found nothing (the exact
    path missed, the rglob fallback was ambiguous), the restore skipped them
    all, and the overlay was left with neither their ``.cpp`` nor their
    ``.f``.  The test binaries then referenced ``chkxer_64_`` with nothing
    defining it:

        /usr/bin/ld: ... undefined reference to `chkxer_64_'

    which names no file, so the bisect read it as a global error and aborted
    after 33 bad apples.  A key has no homonym problem: it is a path.
    """
    out: set[str] = set()
    for p in overlay_dir.rglob('*.cpp'):
        rel = p.relative_to(overlay_dir).with_suffix('.f')
        out.add(rel.as_posix())
    return out


def _stem_index(overlay_dir: Path, suffix: str) -> dict[str, Path]:
    """Map lowercase stem -> path for every ``*<suffix>`` in the overlay.

    Built once per overlay per suffix and memoised (see
    ``_SEARCH_DIRS_CACHE``); the file set is stable during one
    ``_build_mixed``.  This replaces a per-stem directory walk that made the
    overlay build O(stems x dirs).
    """
    key = f'{overlay_dir.resolve()}|{suffix}'
    cached = _STEM_INDEX_CACHE.get(key)
    if cached is not None:
        return cached
    index: dict[str, Path] = {}
    for p in overlay_dir.rglob(f'*{suffix}'):
        if p.is_file():
            index.setdefault(p.stem.lower(), p)
    _STEM_INDEX_CACHE[key] = index
    return index


def _overlay_search_dirs(overlay_dir: Path) -> list[Path]:
    """Directories under the overlay that can hold corpus sources.

    Derived from the tree (every directory that currently contains a Fortran
    source), not a hand-kept list: LAPACK's sources live in SRC/, BLAS/SRC/,
    INSTALL/, TESTING/**, SRC/VARIANTS/**, and the build-generated
    ``*_64_sources`` trees, and a new subdirectory would be missed by an
    enumeration.  Kept for the diagnostics that summarize the layout.
    """
    key = str(overlay_dir.resolve())
    cached = _SEARCH_DIRS_CACHE.get(key)
    if cached is not None:
        return cached
    dirs: set[Path] = set()
    for p in overlay_dir.rglob('*'):
        if p.is_file() and _is_fortran_src(p):
            dirs.add(p.parent)
    out = sorted(dirs)
    _SEARCH_DIRS_CACHE[key] = out
    return out


def _find_source_path(overlay_dir: Path, stem: str) -> Path | None:
    """Locate *stem*'s Fortran source in the overlay."""
    rel = Path(stem)
    direct = overlay_dir / rel.parent / f'{rel.stem}.f'
    if direct.is_file():
        return direct
    for p in (overlay_dir / rel.parent).glob(f'{rel.stem}.[fF]*'):
        if _is_fortran_src(p):
            return p
    found = _stem_index(overlay_dir, '.f').get(rel.stem.lower())
    return found


def _find_cpp_destination(overlay_dir: Path, stem: str) -> Path | None:
    """Locate *stem*'s .cpp in the overlay, honouring its directory.

    *stem* is a state key (``INSTALL/ilaver.f``, ``TESTING/LIN/chkxer.f``), so
    its own directory is the answer and no search is needed.  Searching a
    fixed ('SRC', 'BLAS/SRC') pair instead answered ``None`` for every stem
    outside those two — so ``_restore_overlay_stem`` gave up on it and the
    overlay kept the ``.cpp`` of a stem that had left the PASS set, which is
    the contamination that function exists to prevent.  INSTALL's ``ilaver``
    is the case that surfaced it: its ``.cpp`` was never found, never
    removed, and the CMake token that names it never reverted.

    A basename fallback is kept for callers that pass a bare stem, but only
    when it names ONE file: the whole point of keying by path is that a
    homonym must not be answered for by another directory's conversion.
    """
    rel = Path(stem)
    direct = overlay_dir / rel.parent / f'{rel.stem}.cpp'
    if direct.is_file():
        return direct
    # Bare-stem callers only, and only when the name is unambiguous.  The
    # overlay is walked once and memoised — the per-stem rglob this replaces
    # made the overlay build O(stems x dirs), which is why a cached index
    # existed at all; keeping it keyed by FULL relative path (not by stem)
    # means the cache cannot answer a homonym with another directory's file,
    # which a stem-keyed index did (`INSTALL/lsame` -> `BLAS/SRC/lsame.cpp`).
    index = _cpp_index(overlay_dir)
    hit = index.get((rel.parent / rel.stem).as_posix())
    if hit is not None:
        return hit
    hits = [p for p in index.values() if p.stem.lower() == rel.stem.lower()]
    if len(hits) == 1:
        return hits[0]
    return None


def _cpp_index(overlay_dir: Path) -> dict[str, Path]:
    """Map overlay-relative path (no suffix) -> .cpp, memoised per overlay.

    Keyed by the whole relative path so two same-named sources in different
    directories stay distinct; the caller may still fall back to a basename
    match when that names exactly one file.
    """
    key = str(overlay_dir.resolve())
    cached = _STEM_INDEX_CACHE.get(key)
    if cached is not None:
        return cached
    index: dict[str, Path] = {}
    for p in overlay_dir.rglob('*.cpp'):
        if p.is_file():
            index.setdefault(p.relative_to(overlay_dir).with_suffix('').as_posix(), p)
    _STEM_INDEX_CACHE[key] = index
    return index


def _find_cpp_in_candidates(cpp_candidates: Path, stem: str) -> Path | None:
    """Locate *stem*'s converted .cpp in ``cpp_candidates``.

    *stem* is a state key (``SRC/ilaenv.f``, ``TESTING/LIN/chkxer.f``,
    ``SRC/lapack_64_sources/ilaenv_64.f``), so — exactly as
    ``_find_cpp_destination`` documents for the overlay side — its own
    directory is the answer and no search is needed.

    This used to reduce *stem* to its basename (``Path(stem).stem``) and take
    the first ``rglob`` hit, which answered a homonym with another
    directory's conversion.  LAPACK has three different ``ilaenv.f`` — the
    library's in ``SRC/`` and one per test tree in ``TESTING/LIN/`` and
    ``TESTING/EIG/`` — so ``TESTING/LIN/ilaenv.f`` adopted ``SRC/``'s
    conversion.  The overlay then held ONE conversion at three paths, and the
    translation units built from it called the library's ``ILAENV2STAGE``
    where their own source calls the test tree's:

        TESTING/LIN/ilaenv.cpp:548: error: 'iparmq_' was not declared in this scope
        _ret_ilaenv_ = F2C_ABI_PROC(iparmq)(...)

    (the test trees' ``ilaenv.f`` defines ``ILAENV`` and ``ILAENV2STAGE`` and
    no ``IPARMQ``; ``SRC/ilaenv.f`` is the one that calls it).

    The basename fallback is kept for callers that pass a bare stem, but only
    when it names ONE file: the whole point of keying by path is that a
    homonym must not be answered for by another directory's conversion.
    """
    if not cpp_candidates.is_dir():
        return None
    rel = Path(stem)
    direct = cpp_candidates / rel.parent / f'{rel.stem}.cpp'
    if direct.is_file():
        return direct
    index = _cpp_index(cpp_candidates)
    hit = index.get((rel.parent / rel.stem).as_posix())
    if hit is not None:
        return hit
    hits = [p for p in index.values() if p.stem.lower() == rel.stem.lower()]
    if len(hits) == 1:
        return hits[0]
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

    **Both halves of the replacement are undone.**  ``_apply_cpp_replacement``
    DELETES the overlay's Fortran source when it writes the ``.cpp``, so
    removing only the ``.cpp`` leaves the stem with no source at all — and
    the CMake token, which the rewrite already turned into ``.cpp``, then
    names a file that does not exist:

        CMake Error at .../INSTALL/CMakeLists.txt:20 (add_executable):
          Cannot find source file: ilaver.cpp

    Observed live on 2026-09-14: ``INSTALL/ilaver.f`` was TODO (never in the
    PASS set), the overlay held neither ``ilaver.f`` nor ``ilaver.cpp``, and
    configure failed for the whole project.  MYSTRAN's version copies the
    source back (``shutil.copy2``); this one only checked that a pristine
    copy existed somewhere, which is not the same thing.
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
    # Find the pristine Fortran source to restore.  The overlay's copy is
    # gone (the apply deleted it), so this comes from the corpus tree.
    src_f = _find_pristine_source(stem)
    cpp.unlink()
    if src_f is not None:
        dst_f = cpp.with_suffix(src_f.suffix)
        if not dst_f.exists():
            shutil.copy2(src_f, dst_f)
    return True


def _find_pristine_source(stem: str) -> Path | None:
    """The corpus's untouched Fortran source for *stem*.

    ``stem`` is the state key (``INSTALL/ilaver.f``); its directory is the
    one to look in, so two sources of the same name in different directories
    resolve to their own file.  Falls back to a name search only when the
    key's own directory has no answer.
    """
    rel = Path(stem)
    want = rel.stem.lower()
    direct = LAPACK_ROOT / rel
    if direct.is_file() and _is_fortran_src(direct):
        return direct
    # The key may carry a promoted directory (BLAS/SRC) or a bare name.
    candidates = [p for p in LAPACK_ROOT.rglob(f'{rel.stem}.[fF]*')
                  if p.is_file() and _is_fortran_src(p)
                  and p.stem.lower() == want]
    if len(candidates) == 1:
        return candidates[0]
    # Several homonyms: prefer the one whose directory ends with the key's.
    for p in candidates:
        if str(p.parent).endswith(str(rel.parent)):
            return p
    return None


def _discard_foreign_caches(src_dir: Path, build_dir: Path) -> None:
    """Clear every CMake cache under *build_dir* this configure cannot reuse.

    edd_loop drives TWO entry points over ONE build dir (``ctx.build_curr``):
    the pure-Fortran baseline, whose source dir is the corpus root, and the
    mixed build, whose source dir is the overlay
    (``<build_dir>/src_overlay``).  CMake checks a reused cache's source dir
    before it configures, so the second entry point used to die outright —
    every stem promoted after a baseline, because the failure is the cache's
    identity and not anything about the sources (the overlay's ``0/1 applied``
    line only proves the configure never happened).

    Which caches that is — including the ones LAPACK's own ``try_compile``
    nests inside the build dir — is ``src.cmake_build``'s rule.  Only caches
    are removed, never the build dir: it holds the overlay the caller just
    materialised, and deleting it here would leave this very call pointing at
    a path that no longer exists.
    """
    for f in discard_foreign_caches(src_dir, build_dir):
        _info(f"cmake cache rooted at {f.home} — discarding it for {src_dir}")


def _cmake_build(src_dir: Path, build_dir: Path, jobs: int,
                 build_type: str, reconfigure: bool = False,
                 extra_fflags: str = '') -> tuple[bool, str]:
    """Configure (if needed) and build.  Returns ``(ok, output)``."""
    cache = build_dir / CACHE_NAME
    # A cache generated from another source tree cannot be reused at all, so
    # clear it before deciding whether a configure is needed.
    _discard_foreign_caches(src_dir, build_dir)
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
        # Both sides are KEYS now (see _overlay_cpp_stems): comparing keys
        # against bare names would put every converted stem in ``removed``
        # and restore the whole overlay to Fortran.
        removed = overlay_cpp - {Path(k).as_posix() for k in pass_wip}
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
_REFERENCE_JSON = 'reference.json'        # the recorded reference measurement

# How many times the reference suite is timed before its median is recorded.
# MYSTRAN's timebench does the same (Phase B, `--repeat`, median); the reason
# is the same here: a single wall time on a loaded machine is not a baseline.
# Measured spread over 5 reference runs: 14.60 / 14.63 / 14.66 / 14.66 /
# 14.69s — tight, but "tight when I happened to look" is not a recorded fact.
_REFERENCE_RUNS = 5


def bench_argv(env):
    """The suite runs in a built tree, not on one executable.

    ``-x`` receives that tree; the suite discovers its own registrations.
    No ``--baseline``: there is no golden to compare against — each driver
    already checks itself, so a baseline flag would be meaningless rather
    than merely ignored.

    Deliberately does NOT forward ``env.timeout`` as ``--timeout``: those are
    two different bounds, and conflating them was a real defect.  ``env.timeout``
    is the EDD harness's bound on the whole benchmark PROCESS (generous, since
    it must outlast every per-test timeout), while the benchmark script's
    ``--timeout`` is CTest's PER-TEST bound — which for this corpus is derived
    from the measured reference (~60s, see PER_TEST_TIMEOUT in
    benchmark_lapack.py).  Passing the process bound through made the per-test
    bound 1800s, so ONE hung driver (ctest keeps the other 7 slots working, but
    a hang still costs its slot for the full 1800s) stretched the gate by half
    an hour per hang.  Measured on a tree with 2 hung drivers: ~30min before,
    277s after.  Letting the benchmark script's own default apply keeps each
    bound owned by the layer that knows what it measures.
    """
    target = env.build_dir if env.build_dir is not None else env.exe
    return ['-x', str(target)]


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
    _record_reference_median(env)
    return 1


def _benchmark_script() -> Path:
    """This corpus's benchmark script, from the sibling skill directory."""
    return (Path(__file__).resolve().parents[2]
            / 'lapack-benchmark' / 'scripts' / 'benchmark_lapack.py')


def _record_reference_median(env) -> None:
    """Time the reference suite ``_REFERENCE_RUNS`` times; persist the median.

    The stamp above answers "did the reference run green?" — this answers
    "how long does it take?", which is what a later C++ run needs in order to
    say anything about speed.  Recording ONE sample would make that baseline
    a single observation of a load-sensitive quantity; recording the median of
    several is the same defence MYSTRAN's timebench uses.

    Diagnostics only: any failure here leaves the stamp (which is what makes
    the origin usable) in place and records what it could.  Never raises —
    an unusable reference *timing* must not cost us a usable reference *run*.
    """
    script = _benchmark_script()
    if not script.is_file():
        return
    runs, cpu_runs, meta = [], [], {}
    for _ in range(_REFERENCE_RUNS):
        try:
            proc = subprocess.run(
                [sys.executable, str(script), '-x', str(env.build_dir),
                 '--json'],
                capture_output=True, text=True, timeout=env.timeout,
                cwd=str(PROJECT_ROOT))
        except (subprocess.TimeoutExpired, OSError):
            continue
        try:
            # --json prints the result object, but the PASS/FAIL summary line
            # follows it on stdout.  Take the FIRST complete JSON value rather
            # than assuming the object runs to EOF — a trailing line made
            # json.loads reject the whole payload (silently, as a skipped run).
            start = proc.stdout.index('{')
            payload, _ = json.JSONDecoder().raw_decode(proc.stdout[start:])
        except (ValueError, json.JSONDecodeError):
            continue
        if not payload.get('ok'):
            continue
        runs.append(float(payload['elapsed_s']))
        cpu_runs.append(float(payload.get('driver_cpu_s') or 0.0))
        meta = {k: payload.get(k) for k in
                ('jobs', 'timeout_s', 'ctest_passed', 'lapack_run',
                 'lapack_numerr', 'lapack_otherr', 'blas_run',
                 'blas_numerr', 'blas_otherr')}
    if not runs:
        return
    def _median(xs: list) -> float:
        xs = sorted(xs)
        n = len(xs)
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0
    record = {
        'check': str(env.build_dir),
        'runs': len(runs),
        'wall_runs_s': runs,
        'wall_median_s': round(_median(runs), 2),
        'driver_cpu_median_s': round(_median(cpu_runs), 2),
        **{k: v for k, v in meta.items() if v is not None},
    }
    try:
        (env.origin_dir / _REFERENCE_JSON).write_text(
            json.dumps(record, indent=2) + '\n')
    except OSError:
        pass


if __name__ == '__main__':
    sys.exit(main())


def _stem_compiled_as_cpp(build_dir: Path, stem: str,
                          cpp_candidates: Path | None = None) -> bool:
    """Did *stem* build from its .cpp in this tree?

    LAPACK's overlay is ``<build>/src_overlay`` with the sources in their
    corpus subdirectories (SRC/, BLAS/SRC/, INSTALL/, TESTING/**), and the
    compiler is driven by the overlay's own CMake tree — so the object names
    are CMake's (``<stem>.cpp.o`` under the target's CMakeFiles dir, or
    ``<stem>.f.o`` if the stem stayed Fortran).

    A stem counts as compiled when the overlay holds ``<stem>.cpp`` (no
    Fortran sibling left at that path) and some object newer than the
    candidate exists anywhere in the build tree.
    """
    overlay = build_dir / 'src_overlay'
    if not overlay.is_dir():
        return False
    rel = Path(stem)
    cpp = overlay / rel.parent / f'{rel.stem}.cpp'
    if not cpp.is_file():
        # A stem of the BUILD tree lands somewhere else.  LAPACK generates its
        # `_64` mirrors into the build tree, and only while their input is
        # still Fortran — once the overlay holds the base as `.cpp` the CMake
        # helper has no Fortran input and generates no mirror.  So there is
        # nothing at `<overlay>/<dir>/<stem>.f` to replace, and the overlay
        # adopts the converted twin IN PLACE from the `cpp_candidates` tree it
        # links in (see _link_cpp_candidates).  That tree is the twin's home;
        # a corpus source's is the overlay itself.  Which one a stem uses is a
        # property of the corpus's build, so the guard accepts either rather
        # than re-deriving the rule and drifting from it.
        cand = overlay / 'cpp_candidates' / rel.parent / f'{rel.stem}.cpp'
        if cand.is_file():
            cpp = cand
        else:
            found = _find_cpp_destination(overlay, stem)
            if found is None:
                return False
            cpp = found
    for sib in cpp.parent.glob(f'{rel.stem}.[fF]*'):
        if sib != cpp:
            return False
    name = rel.stem
    objs = [o for o in build_dir.rglob(f'{name}.cpp.o')]
    if not objs:
        objs = [o for o in build_dir.rglob(f'{name}.o')]
        if not objs:
            return False
    if cpp_candidates is not None:
        src = _find_cpp_in_candidates(cpp_candidates, stem)
        if src is not None and src.is_file():
            if max(o.stat().st_mtime for o in objs) < src.stat().st_mtime:
                return False
    return True
