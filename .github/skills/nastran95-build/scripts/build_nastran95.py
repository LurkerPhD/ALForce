#!/usr/bin/env python3
"""
NASTRAN-95 Unified Build Script
================================
Builds NASTRAN-95 completely out-of-source. Two modes:

  * Pure Fortran  (no --f2c-state)  → matches build_nastran95_fort.py exactly
  * Mixed F/C++   (--f2c-state)     → matches build_nastran95_cpp.py build phase

This skill does ONLY compilation — no pipeline, no benchmark, no state management.

Usage:
    pypy3 build_nastran95.py                                    # Pure Fortran
    pypy3 build_nastran95.py --f2c-state path/to/f2c_state.json # Mixed F/C++
    pypy3 build_nastran95.py --f2c-state state.json --incremental
    pypy3 build_nastran95.py --clean
    pypy3 build_nastran95.py --mode release
"""

from __future__ import annotations

import sys
import shutil
import subprocess
import argparse
import json
import hashlib
import time
import re
from pathlib import Path
from os import cpu_count

_LD_WARN_PATTERNS = [
    re.compile(r'/usr/bin/ld: warning: size of symbol'),
    re.compile(r'/usr/bin/ld: warning: NOTE: size discrepancies'),
]

# ── Paths ──────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
SOURCE_MIS   = NASTRAN_ROOT / 'source' / 'mis'
SOURCE_MDS   = NASTRAN_ROOT / 'source' / 'mds'
SOURCE_BD    = NASTRAN_ROOT / 'source' / 'bd'
RUNTIME_DIR  = PROJECT_ROOT / 'src'

DEFAULT_BUILD_DIR = PROJECT_ROOT / 'build_nastran' / 'nastran_cpp'

# The harness looks for the built binary here; declared rather than assumed.
# (edd/config.import_builder used to default a missing BINARY_NAME to
# 'nastran', which is this corpus's name living in the generic loader.)
BINARY_NAME = 'nastran'

# ── ANSI colors ────────────────────────────────────────────────
_C = {
    'green': '\033[32m',
    'red': '\033[31m',
    'yellow': '\033[33m',
    'cyan': '\033[36m',
    'bold': '\033[1m',
    'reset': '\033[0m',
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


def _filter_build_output(text: str) -> str:
    """Strip known-spurious linker warnings from build output."""
    lines = text.split('\n')
    filtered = []
    skip_next = False
    for line in lines:
        if skip_next:
            if 'NOTE: size discrepancies' in line:
                skip_next = False
                continue
            skip_next = False
        if 'ld: warning: size of symbol' in line:
            skip_next = True
            continue
        filtered.append(line)
    return '\n'.join(filtered)


# ═══════════════════════════════════════════════════════════════
# Compiler flags
# ═══════════════════════════════════════════════════════════════

def _get_flags(mode: str) -> tuple[str, str]:
    """Return (fflags, cxxflags) for the given build mode."""
    # C++ diagnostic suppressions (third-party / known-false-positive only):
    #   -Wno-ignored-attributes  — Eigen's SIMD packet traits emit this under
    #                              g++ on every arr instantiation (~10k lines
    #                              in a full build); Eigen headers are third
    #                              party and the warning is a g++ quirk.
    #   -Wno-stringop-overflow   — g++'s static analyzer cannot see through
    #                              F2C COMMON-buffer aliasing (gnfiat.cpp
    #                              dsname_[7120] access via common_ref offset
    #                              is flagged as a 80-byte overflow); it is a
    #                              false positive on valid generated code.
    _warn_suppress = ' -Wno-ignored-attributes -Wno-stringop-overflow'
    if mode == "release":
        fflags = ' '.join([
            '-O2', '-w', '-fno-range-check', '-fno-automatic', '-fcray-pointer', '-finit-local-zero',
            '-fallow-argument-mismatch', '-fallow-invalid-boz',
            '-fno-tree-copy-prop', '-fno-tree-dominator-opts',
            '-fno-tree-dse', '-fno-tree-fre',
            '-fno-code-hoisting', '-fno-tree-pre',
        ])
        cxxflags = ' '.join([
            '-std=c++17', '-O2', '-fcf-protection=none', '-MMD', '-MP',
            '-fno-strict-aliasing',
            # g++ distributes runtime-bounded zero loops into memset calls
            # (gfortran inlines); for small per-call clears in numeric kernels
            # the call is overhead (perf_gmmats repro 1.37x -> 1.17x).  The
            # loop and memset are semantically identical stores, so this only
            # changes lowering, never results.
            '-fno-tree-loop-distribute-patterns',
        ])
    else:  # debug
        fflags = ' '.join([
            '-O0', '-w', '-fno-range-check', '-fno-automatic', '-fcray-pointer', '-finit-local-zero',
            '-fallow-argument-mismatch', '-fallow-invalid-boz',
            '-fno-tree-copy-prop', '-fno-tree-dominator-opts',
            '-fno-tree-dse', '-fno-tree-fre',
            '-fno-code-hoisting', '-fno-tree-pre',
        ])
        cxxflags = ' '.join([
            '-std=c++17', '-O0', '-fcf-protection=none', '-MMD', '-MP',
            '-fno-strict-aliasing',
        ])
    # Debug info only in non-release modes.  Release NASTRAN all-C++ must
    # NOT carry `-g`: full DWARF over 1846 generated .cpp files bloats the
    # binary to ~1.48 GB (measured), and every benchmark test spawns the
    # binary fresh, so the per-test process startup on that debug blob is
    # the dominant cost — all-cpp NASTRAN benchmark ~2x pure-Fortran, while
    # MYSTRAN (release, no -g) is at ~1.16x.  Pure debug info never affects
    # behavior; the 998-EQUIVALENCE correctness needs -fno-strict-aliasing
    # (kept above), not -g.
    if mode != "release":
        fflags += ' -g'
        cxxflags += ' -g' + _warn_suppress
    else:
        cxxflags += _warn_suppress
    return fflags, cxxflags

def _file_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file, returning hex digest."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


BUILD_TAG_FILENAME = ".build_tag"


def _write_build_tag(build_dir: Path, nastran_exe: Path, clean_first: bool) -> bool:
    """Write .build_tag recording binary hash + build time.

    Returns True if tag was written/updated, False if unchanged.
    """
    tag_file = build_dir / BUILD_TAG_FILENAME
    if not nastran_exe.exists():
        print(f"{_ts()} [WARNING] nastran binary not found — skipping build tag")
        return False

    current_hash = _file_sha256(nastran_exe)

    if not clean_first and tag_file.exists():
        prev_hash = ""
        for line in tag_file.read_text().splitlines():
            if line.startswith("BINARY_HASH="):
                prev_hash = line.split("=", 1)[1]
                break
        if current_hash == prev_hash:
            return False

    timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    tag_file.write_text(f"BINARY_HASH={current_hash}\nBUILD_TIME={timestamp}\n")
    print(f"    {_ts()} Build tag updated: {timestamp} (hash={current_hash[:12]}...)")
    return True


def _symlink_or_copy(src: Path, dst: Path) -> None:
    """Symlink *src* → *dst*, falling back to copy if symlink fails."""
    if dst.is_symlink() or dst.exists():
        dst.unlink()
    try:
        dst.symlink_to(src.resolve())
    except OSError:
        shutil.copy2(str(src), str(dst))


def _is_valid_link(dst: Path, src: Path) -> bool:
    """True when *dst* already resolves to *src* (symlink or copy).

    Lets callers skip re-linking unchanged artifacts so their mtime stays
    older than the built .o — re-linking refreshes the symlink mtime and
    makes make rebuild the object every iteration.
    """
    if not dst.exists():
        return False
    try:
        if dst.is_symlink():
            return dst.resolve() == src.resolve()
        return dst.stat().st_size == src.stat().st_size
    except OSError:
        return False


# ═══════════════════════════════════════════════════════════════
# Mixed-mode helpers (from build_nastran95_cpp.py)
# ═══════════════════════════════════════════════════════════════

def _pch_rule_make(build_dir: Path, default_goal: str = 'all', cxxflags: str = '') -> str:
    """Return Makefile rules for precompiled header (PCH).

    The PCH covers ``runtime/common.h`` and all its transitive includes
    (array.h, array_v2.h, Eigen/Dense, write.h, io.h, etc.).  A symlink
    tree at ``$(BUILD_DIR)/pch/runtime → src/runtime`` is created by
    ``_setup_build_dir``; ``-I$(BUILD_DIR)/pch`` is the first include
    path so that GCC finds the header (and its .gch) there first.

    The PCH must be built with EXACTLY the preprocessor state the consuming
    translation units have at their ``#include "runtime/common.h"`` point:
    every generated ``.cpp`` defines ``F2C_COMPILER_GFORTRAN`` /
    ``F2C_ABI_GFORTRAN`` / ``F2C_FC_GFORTRAN`` before the include, and the
    mis/mds/bd TUs compile WITHOUT ``-fPIC``.  Building the .gch with the
    root CXXFLAGS — which carry ``-fPIC`` for libfcom.so — makes GCC silently
    reject the PCH for every TU ("created and used with different settings
    of -fpie"), forcing a full 6.7MB-Eigen re-parse per translation unit.
    ``PCHFLAGS`` = base flags + the F2C_* defines, no ``-fPIC``.
    """
    return f"""# ── Precompiled header (covers runtime/common.h + Eigen + all runtime) ──
.DEFAULT_GOAL := {default_goal}
PCH = $(BUILD_DIR)/pch/runtime/common.h.gch
PCH_D = $(PCH:.gch=.d)
# All runtime headers are transitive includes of common.h; any change to one
# must rebuild the PCH (gcc otherwise silently serves the stale .gch and the
# edited header is ignored).  $(RUNTIME_DIR)/runtime is src/runtime, the
# symlink tree under $(BUILD_DIR)/pch/runtime points back to it.
RUNTIME_HEADERS = $(wildcard $(RUNTIME_DIR)/runtime/*.h)
PCHFLAGS = {cxxflags} -DF2C_COMPILER_GFORTRAN= -DF2C_ABI_GFORTRAN= -DF2C_FC_GFORTRAN= -I$(BUILD_DIR)/pch -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime

$(PCH): $(BUILD_DIR)/pch/runtime/common.h $(RUNTIME_HEADERS)
\t$(CXX) $(PCHFLAGS) -w -x c++-header -c $< -o $@

-include $(PCH_D)

"""


def _gen_root_makefile(build_dir: Path, cxxflags: str) -> str:
    """Root Makefile: build libfcom.so from common_blocks.cpp (if available)."""
    bin_dir = build_dir / 'bin'
    pch = _pch_rule_make(build_dir, default_goal='all', cxxflags=cxxflags)

    has_cb = (build_dir / 'common_blocks.cpp').exists()
    if not has_cb:
        # No pipeline output yet — empty Makefile
        return f"""# Root Makefile — no-op (no pipeline output yet)
BUILD_DIR = {build_dir}
BIN_DIR = {bin_dir}

all:
\t@true

.PHONY: all
"""

    return f"""# Root Makefile — COMMON block shared library
DELETE = rm -f
CXX = g++
CXXFLAGS += {cxxflags} -I$(BUILD_DIR)/pch -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -fPIC
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_dir}
BIN_DIR = {bin_dir}

{pch}.SUFFIXES:
.PHONY: all clean

-include $(wildcard *.d)

all: $(BIN_DIR)/libfcom.so

common_blocks.o: common_blocks.cpp $(PCH)
\t$(CXX) $(CXXFLAGS) -c -o $@ $<

$(BIN_DIR)/libfcom.so: common_blocks.o | $(BIN_DIR)
\t$(CXX) -shared -o $@ $<
$(BIN_DIR):
\t@mkdir -p $(BIN_DIR)

clean:
\t-$(DELETE) common_blocks.o
\t-$(DELETE) $(BIN_DIR)/libfcom.so
\t-$(DELETE) *.d
"""


_FORTRAN_EXTS = {'.f', '.f90', '.f95', '.f03', '.f08', '.for', '.f77', '.com', '.COM'}


def _is_fortran_src(p: Path) -> bool:
    return p.suffix in _FORTRAN_EXTS


def _all_stems_in_dir(d: Path) -> set[str]:
    """Return all Fortran source stems in a directory (.f, .f90, etc.)."""
    stems: set[str] = set()
    for pat in ('*.f', '*.f90', '*.f95', '*.f03', '*.f08', '*.for', '*.f77'):
        stems.update(p.stem for p in d.glob(pat))
    return stems


def _gen_mis_makefile(build_mis: Path, converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for MIS library with explicit .f/.cpp lists."""
    all_stems = sorted(_all_stems_in_dir(build_mis))
    f_list  = [f'{s}.f' for s in all_stems if s not in converted]
    cpp_list = [f'{s}.cpp' for s in all_stems
                if s in converted and (build_mis / f'{s}.cpp').exists()]
    f_objs  = [f'{s}.o' for s in all_stems if s not in converted]
    cpp_objs = [f'{s}.o' for s in all_stems
                if s in converted and (build_mis / f'{s}.cpp').exists()]

    all_objs = f_objs + cpp_objs

    rules_f = '\n'.join(
        f'{o}: {f}\n\t$(FC) $(FFLAGS) -c -o $@ $<'
        for f, o in zip(f_list, f_objs)
    ) if f_list else '# (no Fortran sources)'

    rules_cpp = '\n'.join(
        f'{o}: {c} $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
        for c, o in zip(cpp_list, cpp_objs)
    ) if cpp_list else '# (no C++ sources)'

    pch_rule = _pch_rule_make(build_mis.parent, default_goal='default', cxxflags=cxxflags)

    return f"""# MIS Library Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR)/pch -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates -lstdc++
AR = ar
MOD = cr
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mis.parent}

ALL_OBJS = {' '.join(all_objs)}

{pch_rule}default: libnastran.a
all: libnastran.a

-include $(wildcard *.d)

libnastran.a: $(ALL_OBJS)
\t$(AR) $(MOD) -o $@ $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) libnastran.a
clean:
\t-$(DELETE) *.o
\t-$(DELETE) *.d
"""


def _gen_bd_makefile(build_bd: Path, converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for Block Data objects — explicit source paths."""
    all_stems = sorted(_all_stems_in_dir(build_bd))
    f_list  = [f'{s}.f' for s in all_stems if s not in converted]
    cpp_list = [f'{s}.cpp' for s in all_stems
                if s in converted and (build_bd / f'{s}.cpp').exists()]

    rules_f = '\n'.join(
        f'{s}.o: {s}.f\n\t$(FC) $(FFLAGS) -c -o $@ $<'
        for s in all_stems if s not in converted
    ) if any(s not in converted for s in all_stems) else '# (no Fortran sources)'

    rules_cpp = '\n'.join(
        f'{s}.o: {s}.cpp $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
        for s in all_stems
        if s in converted and (build_bd / f'{s}.cpp').exists()
    ) if any(s in converted and (build_bd / f'{s}.cpp').exists()
            for s in all_stems) else '# (no C++ sources)'

    all_objs = [f'{s}.o' for s in all_stems]

    pch_rule = _pch_rule_make(build_bd.parent, default_goal='default', cxxflags=cxxflags)

    return f"""# BD Archive Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR)/pch -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates
AR = ar
MOD = cr
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_bd.parent}

ALL_OBJS = {' '.join(sorted(set(all_objs)))}

{pch_rule}default: all
all: $(ALL_OBJS)

-include $(wildcard *.d)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) libbd.a
clean:
\t-$(DELETE) *.o
\t-$(DELETE) *.d
"""


def _gen_mds_makefile(build_mds: Path, build_bd: Path, build_mis: Path,
                      converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for MDS executables — mixed Fortran / C++."""
    all_stems = sorted(_all_stems_in_dir(build_mds))
    f_list  = [f'{s}.f' for s in all_stems if s not in converted]
    cpp_list = [f'{s}.cpp' for s in all_stems
                if s in converted and (build_mds / f'{s}.cpp').exists()]

    all_objs_local = [f'{s}.o' for s in all_stems]

    bd_objs = sorted(
        f'../bd/{p.stem}.o' for p in build_bd.iterdir()
        if _is_fortran_src(p)
        and (p.stem not in converted or not (build_bd / f'{p.stem}.cpp').exists())
    )
    bd_cpp_objs = sorted(
        f'../bd/{p.stem}.o' for p in build_bd.iterdir()
        if _is_fortran_src(p)
        and p.stem in converted and (build_bd / f'{p.stem}.cpp').exists()
    )

    rules_f = '\n'.join(
        f'{s}.o: {s}.f\n\t$(FC) $(FFLAGS) -c -o $@ $<'
        for s in all_stems if s not in converted
    ) if any(s not in converted for s in all_stems) else '# (no Fortran sources)'

    rules_cpp = '\n'.join(
        f'{s}.o: {s}.cpp $(PCH)\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
        for s in all_stems
        if s in converted and (build_mds / f'{s}.cpp').exists()
    ) if any(s in converted and (build_mds / f'{s}.cpp').exists()
            for s in all_stems) else '# (no C++ sources)'

    nastran_objs = [
        'bldpk.o', 'bldpki.o', 'bldpkn.o', 'bpack.o', 'bunpak.o', 'bunpk.o',
        'btstrp.o', 'corwds.o', 'dbmalb.o', 'dbmdia.o', 'dbmdmp.o', 'dbmfdp.o',
        'dbmint.o', 'dbmio.o', 'dbmlbk.o', 'dbmnam.o', 'dbmmov.o', 'dbmrel.o',
        'dbmrlb.o', 'dbmstf.o', 'dbmmgr.o', 'defcor.o', 'dsblpk.o', 'dsbpnk.o',
        'dsbrc1.o', 'dscpos.o', 'dsclos.o', 'dsopen.o', 'dsefwr.o', 'dsinqr.o',
        'dsfwr1.o', 'dsgefl.o', 'dsgncl.o', 'dsgnop.o', 'dsgnrd.o', 'dsgnwr.o',
        'dshxdd.o', 'dshxdp.o', 'dsiodd.o', 'dsipk1.o', 'dsmsg.o', 'dsmsg1.o',
        'dsocff.o', 'dsopff.o', 'dsprcl.o', 'dsread.o', 'dswrit.o', 'dsrdmb.o',
        'dsrdnb.o', 'dsrdpb.o', 'dsrlse.o', 'dssdcb.o', 'dssend.o', 'dssize.o',
        'dsskfb.o', 'dsskff.o', 'dsskrc.o', 'dsspos.o', 'dsupkc.o', 'dswrnb.o',
        'dswrt1.o', 'dsxfsz.o', 'dummy.o', 'emgsoc.o', 'endget.o', 'endgtb.o',
        'endput.o', 'eof.o', 'errtrc.o', 'exfort.o', 'forwrt.o', 'getstb.o',
        'getstr.o', 'geturn.o', 'gnfiat.o', 'intpk.o', 'intpki.o', 'k2b.o',
        'khrbcd.o', 'khrfn1.o', 'khrfn4.o', 'nasopn.o', 'numtyp.o', 'putstr.o',
        'rectyp.o', 'rdblk.o', 'rfopen.o', 'sgino.o', 'skpfil.o', 'sofio.o',
        'umffd.o', 'wrtblk.o', 'wrtfmt.o', 'zblpki.o', 'zntpki.o',
        'bckrec.o', 'fwdrec.o', 'close.o', 'open.o', 'qopen.o', 'rewind.o',
        'filpos.o', 'savpos.o', 'pack.o', 'unpack.o', 'read.o', 'write.o',
        'klock.o', 'tdate.o', 'cputim.o', 'nastim.o', 'waltim.o',
    ]

    all_bd_objs = ' '.join(bd_objs + bd_cpp_objs)
    lib_path = (build_mis / 'libnastran.a').as_posix()

    pch_rule = _pch_rule_make(build_mds.parent, default_goal='default', cxxflags=cxxflags)

    has_cxx = bool(converted)
    ldflags = '-lstdc++' if has_cxx else ''
    fcomlib = '-L$(BUILD_DIR)/bin -lfcom -Wl,-rpath,$(BUILD_DIR)/bin'
    # When C++ files are present, check if a fix_common_sizes.c file exists.
    # This is compiled with gcc (C, not C++) to produce C (COMMON) symbols
    # that merge cleanly with Fortran COMMON (C) symbols, overriding with
    # the correct size when a converted file declared a larger COMMON.
    cb_fix_obj = ''
    cb_fix_rule = ''
    cb_fix_path = build_mds.parent / 'fix_common_sizes.c'
    if has_cxx and cb_fix_path.exists():
        cb_fix_obj = '$(BUILD_DIR)/fix_common_sizes.o'
        cb_fix_rule = '\n$(BUILD_DIR)/fix_common_sizes.o: $(BUILD_DIR)/fix_common_sizes.c\n' + \
            '\tgcc -fcommon -c -o $@ $<\n'

    return f"""# MDS Executables Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR)/pch -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mds.parent}
BIN_DIR = $(BUILD_DIR)/bin
NASTTRAN_OBJS = {' '.join(nastran_objs)}
BD_OBJS = {all_bd_objs}
LIBNASTRAN = {lib_path}
LDFLAGS = {ldflags}
FCOMLIB = {fcomlib}
CB_FIX_OBJ = {cb_fix_obj}

{pch_rule}default: $(BIN_DIR)/nastran
all: $(BIN_DIR)/nastran $(BIN_DIR)/chkfil $(BIN_DIR)/nastplot

-include $(wildcard *.d)

$(BIN_DIR)/nastran: nastran.f90 $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(LIBNASTRAN) $(CB_FIX_OBJ) | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $< $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(CB_FIX_OBJ) $(LIBNASTRAN) $(FCOMLIB) $(LDFLAGS) -Wl,--no-warn-mismatch

$(BIN_DIR)/chkfil: chkfil.f | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $<

$(BIN_DIR)/nastplot: nastplot.f | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $<

$(BIN_DIR):
\t@mkdir -p $(BIN_DIR)

{rules_f}

{rules_cpp}
{cb_fix_rule}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) $(BIN_DIR)/nastran $(BIN_DIR)/chkfil $(BIN_DIR)/nastplot
clean:
\t-$(DELETE) *.o
\t-$(DELETE) *.d
"""


def _regenerate_makefiles(build_dir: Path, converted: set[str], fflags: str, cxxflags: str) -> None:
    """Write Makefiles for root, mis/, bd/, mds/ with current converted set.

    *converted* may contain relative-path keys (``"mis/sdr1a"``) or bare stems
    (``"sdr1a"``).  The Makefiles compare against bare stems, so the prefix is
    stripped automatically.
    """
    bare_stems = {Path(s.split('/')[-1]).stem for s in converted}
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'

    # Ensure directories exist (may not after --fresh wipe)
    build_dir.mkdir(parents=True, exist_ok=True)
    build_mis.mkdir(parents=True, exist_ok=True)
    build_bd.mkdir(parents=True, exist_ok=True)
    build_mds.mkdir(parents=True, exist_ok=True)

    (build_dir / 'Makefile').write_text(
        _gen_root_makefile(build_dir, cxxflags))
    (build_mis / 'Makefile').write_text(
        _gen_mis_makefile(build_mis, bare_stems, fflags, cxxflags))
    (build_bd / 'Makefile').write_text(
        _gen_bd_makefile(build_bd, bare_stems, fflags, cxxflags))
    (build_mds / 'Makefile').write_text(
        _gen_mds_makefile(build_mds, build_bd, build_mis, bare_stems, fflags, cxxflags))


def _setup_build_dir(build_dir: Path, cpp_candidates_dir: Path | None = None) -> None:
    """Create build/{mis,mds,bd}/ with symlinks to ALL source files.

    If *cpp_candidates_dir* is not given, defaults to ``build_dir / 'cpp_candidates'``.
    Also sets up ``build_dir/pch/runtime → src/runtime`` for precompiled headers.
    """
    source_root_map = {
        'mis': SOURCE_MIS,
        'mds': SOURCE_MDS,
        'bd':  SOURCE_BD,
    }
    for subname, src_dir in source_root_map.items():
        d = build_dir / subname
        d.mkdir(parents=True, exist_ok=True)
        for item in src_dir.iterdir():
            if not _is_fortran_src(item):
                continue
            dst = d / item.name
            if not dst.exists():
                _symlink_or_copy(item, dst)
        # Remove stale libnastran.a (may be a symlink to empty source file)
        stale_lib = d / 'libnastran.a'
        if stale_lib.is_symlink() or stale_lib.exists():
            stale_lib.unlink()
    (build_dir / 'bin').mkdir(parents=True, exist_ok=True)

    # ── Precompiled header directory: pch/runtime → src/runtime ──
    _setup_pch_dir(build_dir)

    cpp_candidates = cpp_candidates_dir or (build_dir / 'cpp_candidates')
    # Symlink cpp_candidates into build dir so -I$(BUILD_DIR)/cpp_candidates works
    link = build_dir / 'cpp_candidates'
    if cpp_candidates.resolve() != link.resolve() and cpp_candidates.exists():
        if link.is_symlink():
            link.unlink()
        elif link.exists():
            shutil.rmtree(link)
        _symlink_or_copy(cpp_candidates, link)
    # Symlink .cpp files from cpp_candidates/{mis,bd,mds} into build/{mis,bd,mds}
    # so the Makefile rules (e.g. "asdmap.o: asdmap.cpp") can find them.
    for subname in ('mis', 'bd', 'mds'):
        src_cpp_dir = cpp_candidates / subname
        dst_dir = build_dir / subname
        if not src_cpp_dir.exists():
            continue
        for cpp_item in src_cpp_dir.iterdir():
            if cpp_item.suffix == '.cpp':
                dst_cpp = dst_dir / cpp_item.name
                if not dst_cpp.exists():
                    _symlink_or_copy(cpp_item, dst_cpp)
    for shared_name in ('common_blocks.h', 'common_blocks.cpp'):
        src = cpp_candidates / shared_name
        if src.exists():
            shutil.copy2(str(src), str(build_dir / shared_name))
    # Copy the strong variant if present (non-BD COMMON block anchors)
    strong_src = cpp_candidates / 'common_blocks_strong.cpp'
    if strong_src.exists():
        shutil.copy2(str(strong_src), str(build_dir / 'common_blocks_strong.cpp'))



def _setup_pch_dir(build_dir: Path) -> None:
    """Create ``build_dir/pch/runtime`` with per-entry symlinks into src/runtime.

    The PCH (``common.h.gch``) is produced next to ``common.h`` by make.  A
    directory symlink ``pch/runtime → src/runtime`` would route that write
    through the link into the source tree (polluting
    ``src/runtime/common.h.gch``) and let make reuse a stale .gch forever.
    Per-file symlinks keep the .gch as a real file in the build directory
    while ``#include "runtime/common.h"`` still resolves via
    ``-I$(BUILD_DIR)/pch``.
    """
    pch_dir = build_dir / 'pch'
    pch_dir.mkdir(parents=True, exist_ok=True)
    pch_runtime = pch_dir / 'runtime'
    src_runtime = (RUNTIME_DIR / 'runtime').resolve()

    # Reset only when the layout is wrong (directory symlink from before the
    # per-file scheme, or a plain copy).  Rebuilding per-file symlinks every
    # iteration refreshes common.h's mtime, which makes make rebuild the PCH
    # and therefore every .o (the .o rules depend on $(PCH)) — full rebuild.
    if pch_runtime.is_symlink():
        pch_runtime.unlink()
        pch_runtime.mkdir(parents=True, exist_ok=True)
    elif not pch_runtime.is_dir():
        pch_runtime.mkdir(parents=True, exist_ok=True)

    pch_runtime.mkdir(parents=True, exist_ok=True)
    # Never link a .gch from src/: the PCH is a BUILD artifact produced by
    # make next to common.h in pch/runtime.  If a stale src/runtime/*.gch
    # were linked here, make would treat $(PCH) as up-to-date (symlink mtime)
    # and serve a stale precompiled header forever, silently ignoring edits
    # to array_v2.h etc.  Drop any pre-existing link that points into src/.
    stale_gch = pch_runtime / 'common.h.gch'
    if stale_gch.is_symlink() and (stale_gch.resolve() == src_runtime / 'common.h.gch'):
        stale_gch.unlink()
    elif stale_gch.exists() and not stale_gch.is_symlink():
        stale_gch.unlink()
    for item in src_runtime.iterdir():
        if item.suffix == '.gch':
            continue  # never symlink precompiled headers out of src/
        dst = pch_runtime / item.name
        if _is_valid_link(dst, item):
            continue
        try:
            if item.is_dir():
                dst.symlink_to(item.resolve(), target_is_directory=True)
            else:
                dst.symlink_to(item.resolve())
        except OSError:
            shutil.copy2(str(item), str(dst))


def _clean_objects(build_dir: Path) -> None:
    """Delete all .o files from root, mis/, bd/, mds/ to force clean rebuild."""
    for sub in ('', 'mis', 'bd', 'mds'):
        d = build_dir / sub
        for o in d.glob('*.o'):
            o.unlink(missing_ok=True)


def _clean_objects_changed(build_dir: Path, prev_converted: set,
                           new_converted: set) -> None:
    """Delete .o only for stems whose compilation mode changed.

    *prev_converted* / *new_converted* are the previous / current PASS+WIP
    stem sets (keys like ``"mis/a42a8.f"`` or bare stems).  A stem whose
    mode switched (.cpp <-> .f) must have its stale .o removed so make
    rebuilds it from the new source; every unchanged object — including
    all pure-Fortran objects — is kept and reused by make.
    """
    def _bare(stems):
        return {Path(s.split('/')[-1]).stem for s in stems}

    changed = _bare(prev_converted) ^ _bare(new_converted)
    if not changed:
        return
    for sub in ('', 'mis', 'bd', 'mds'):
        d = build_dir / sub
        for o in d.glob('*.o'):
            if o.stem in changed:
                o.unlink(missing_ok=True)


def _build_all_mixed(build_dir: Path, jobs: int, fflags: str = '', cxxflags: str = '',
                     incremental: bool = False,
                     converted: set | None = None,
                     prev_converted: set | None = None) -> tuple[bool, str]:
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'

    if not incremental:
        if prev_converted is not None and converted is not None:
            _clean_objects_changed(build_dir, prev_converted, converted)
        else:
            _clean_objects(build_dir)

    parts: list[str] = []

    # ── Root: libfcom.so ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_dir, capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    parts.append(f"=== Root build (libfcom.so) ===\n{out}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── MIS library ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_mis, capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    parts.append(f"=== MIS build ===\n{out}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── BD objects ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_bd, capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    parts.append(f"=== BD build ===\n{out}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── MDS executables ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1', 'all'],
        cwd=build_mds, capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    parts.append(f"=== MDS build ===\n{out}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    return True, '\n\n'.join(parts)


# ═══════════════════════════════════════════════════════════════
# Pure-Fortran-mode helpers (from build_nastran95_fort.py)
# ═══════════════════════════════════════════════════════════════

def _build_mis_fort(build_mis: Path, jobs: int, fflags: str) -> tuple[bool, str]:
    """Build libnastran.a out-of-source (pure Fortran, like build_nastran95_fort.py)."""
    build_mis.mkdir(parents=True, exist_ok=True)

    for src in SOURCE_MIS.iterdir():
        if not _is_fortran_src(src):
            continue
        dst = build_mis / src.name
        if not dst.exists():
            _symlink_or_copy(src, dst)

    # Remove any stale libnastran.a (may be a symlink to an empty source file)
    lib_path = build_mis / 'libnastran.a'
    if lib_path.is_symlink() or lib_path.exists():
        lib_path.unlink()
    # Remove stale .o files to force clean Fortran rebuild (stale C++ .o from
    # a previous mixed build would have wrong symbols for Fortran linking)
    for o in build_mis.glob('*.o'):
        o.unlink(missing_ok=True)

    makefile = build_mis / 'Makefile'
    content = f"""# MIS Library Makefile - Out-of-Source Build
DELETE = rm -f
FC = gfortran
FFLAGS += {fflags}
AR = ar
MOD = cr

SRCF = $(wildcard *.f)
OBJS = $(patsubst %.f,%.o,$(SRCF))

default: libnastran.a
all: libnastran.a

libnastran.a: $(OBJS)
\t$(AR) $(MOD) -o $@ $(OBJS)

%.o: %.f
\t$(FC) $(FFLAGS) -c -o $@ $<

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) libnastran.a
clean:
\t-$(DELETE) *.o
"""
    if makefile.is_symlink() or makefile.exists():
        makefile.unlink()
    makefile.write_text(content)

    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs)], cwd=build_mis,
        capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    if result.returncode != 0:
        return False, out
    return True, out


def _build_bd_fort(build_bd: Path, jobs: int, fflags: str) -> tuple[bool, str]:
    """Compile Block Data files from source/bd/ (pure Fortran).
    Matches build_nastran95_fort.py: uses explicit absolute source paths in rules.
    """
    build_bd.mkdir(parents=True, exist_ok=True)
    bd_files = sorted(f.name for f in SOURCE_BD.iterdir() if _is_fortran_src(f))

    obj_list = []
    rules = []
    for bd_file in bd_files:
        obj = bd_file.replace('.f', '.o')
        obj_list.append(obj)
        src = (SOURCE_BD / bd_file).as_posix()
        rules.append(f"{obj}: {src}\n\t$(FC) $(FFLAGS) -c -o $@ $<")

    makefile = build_bd / 'Makefile'
    content = f"""DELETE = rm -f
FC = gfortran
FFLAGS += {fflags}

OBJS = {' '.join(obj_list)}

default: all
all: $(OBJS)

{chr(10).join(rules)}

.PHONY: clean
clean:
\t-$(DELETE) *.o
"""
    if makefile.is_symlink() or makefile.exists():
        makefile.unlink()
    makefile.write_text(content)

    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs)], cwd=build_bd,
        capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    if result.returncode != 0:
        return False, out
    return True, out


def _build_mds_fort(build_mds: Path, build_bd: Path, build_mis: Path,
                    jobs: int, fflags: str) -> tuple[bool, str]:
    """Build NASTRAN executables out-of-source (pure Fortran).
    Matches build_nastran95_fort.py.
    """
    build_mds.mkdir(parents=True, exist_ok=True)

    for src in SOURCE_MDS.iterdir():
        if not _is_fortran_src(src):
            continue
        dst = build_mds / src.name
        if not dst.exists():
            _symlink_or_copy(src, dst)

    libnastran_path = (build_mis / 'libnastran.a').as_posix()
    bd_dir = build_bd

    nastran_objs = [
        'bldpk.o', 'bldpki.o', 'bldpkn.o', 'bpack.o', 'bunpak.o', 'bunpk.o',
        'btstrp.o', 'corwds.o', 'dbmalb.o', 'dbmdia.o', 'dbmdmp.o', 'dbmfdp.o',
        'dbmint.o', 'dbmio.o', 'dbmlbk.o', 'dbmnam.o', 'dbmmov.o', 'dbmrel.o',
        'dbmrlb.o', 'dbmstf.o', 'dbmmgr.o', 'defcor.o', 'dsblpk.o', 'dsbpnk.o',
        'dsbrc1.o', 'dscpos.o', 'dsclos.o', 'dsopen.o', 'dsefwr.o', 'dsinqr.o',
        'dsfwr1.o', 'dsgefl.o', 'dsgncl.o', 'dsgnop.o', 'dsgnrd.o', 'dsgnwr.o',
        'dshxdd.o', 'dshxdp.o', 'dsiodd.o', 'dsipk1.o', 'dsmsg.o', 'dsmsg1.o',
        'dsocff.o', 'dsopff.o', 'dsprcl.o', 'dsread.o', 'dswrit.o', 'dsrdmb.o',
        'dsrdnb.o', 'dsrdpb.o', 'dsrlse.o', 'dssdcb.o', 'dssend.o', 'dssize.o',
        'dsskfb.o', 'dsskff.o', 'dsskrc.o', 'dsspos.o', 'dsupkc.o', 'dswrnb.o',
        'dswrt1.o', 'dsxfsz.o', 'dummy.o', 'emgsoc.o', 'endget.o', 'endgtb.o',
        'endput.o', 'eof.o', 'errtrc.o', 'exfort.o', 'forwrt.o', 'getstb.o',
        'getstr.o', 'geturn.o', 'gnfiat.o', 'intpk.o', 'intpki.o', 'k2b.o',
        'khrbcd.o', 'khrfn1.o', 'khrfn4.o', 'nasopn.o', 'numtyp.o', 'putstr.o',
        'rectyp.o', 'rdblk.o', 'rfopen.o', 'sgino.o', 'skpfil.o', 'sofio.o',
        'umffd.o', 'wrtblk.o', 'wrtfmt.o', 'zblpki.o', 'zntpki.o',
        'bckrec.o', 'fwdrec.o', 'close.o', 'open.o', 'qopen.o', 'rewind.o',
        'filpos.o', 'savpos.o', 'pack.o', 'unpack.o', 'read.o', 'write.o',
        'klock.o', 'tdate.o', 'cputim.o', 'nastim.o', 'waltim.o',
    ]

    bd_objs = sorted(
        (bd_dir / (f.stem + '.o')).as_posix()
        for f in SOURCE_BD.iterdir() if _is_fortran_src(f)
    )

    ff_objs = ['dbmstf.o', 'dummy.o', 'k2b.o', 'khrbcd.o', 'khrfn1.o',
               'errtrc.o', 'cputim.o', 'waltim.o']

    all_nastran_objs = ' '.join(nastran_objs + bd_objs + ['text77.o'])

    bin_dir = (build_mds.parent / 'bin').as_posix()

    makefile = build_mds / 'Makefile'
    content = f"""DELETE = rm -f
FC = gfortran
FFLAGS += {fflags}

NASTTRAN_OBJS = {' '.join(nastran_objs)}
BD_OBJS = {' '.join(bd_objs)}
FF_OBJS = {' '.join(ff_objs)}
LIBNASTRAN = {libnastran_path}
BIN_DIR = {bin_dir}

default: $(BIN_DIR)/nastran
all: $(BIN_DIR)/nastran $(BIN_DIR)/chkfil $(BIN_DIR)/nastplot

$(BIN_DIR)/nastran: nastran.f90 $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(LIBNASTRAN) | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $< $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(LIBNASTRAN) -Wl,--no-warn-mismatch

$(BIN_DIR)/chkfil: chkfil.f | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $<

$(BIN_DIR)/ff: ff.f $(FF_OBJS) | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $< $(FF_OBJS) $(LIBNASTRAN) -Wl,--no-warn-mismatch

$(BIN_DIR)/nastplot: nastplot.f | $(BIN_DIR)
\t$(FC) $(FFLAGS) -o $@ $<

$(BIN_DIR):
\t@mkdir -p $(BIN_DIR)

%.o: %.f
\t$(FC) $(FFLAGS) -c -o $@ $<

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) $(BIN_DIR)/nastran $(BIN_DIR)/chkfil $(BIN_DIR)/nastplot
clean:
\t-$(DELETE) *.o
"""
    if makefile.is_symlink() or makefile.exists():
        makefile.unlink()
    makefile.write_text(content)

    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs), 'all'], cwd=build_mds,
        capture_output=True, text=True)
    out = _filter_build_output(result.stdout + result.stderr)
    if result.returncode != 0:
        return False, out
    return True, out


# ═══════════════════════════════════════════════════════════════
# Build orchestrators
# ═══════════════════════════════════════════════════════════════

def _build_fort(build_dir: Path, jobs: int, fflags: str, clean: bool) -> tuple[bool, str]:
    """Pure Fortran build — matches build_nastran95_fort.py exactly.
    Returns (success, build_output)."""
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'
    all_out: list[str] = []

    if clean:
        for d in (build_mis, build_bd, build_mds):
            if d.exists():
                shutil.rmtree(d)

    build_dir.mkdir(parents=True, exist_ok=True)

    # Stage 1: MIS library
    msg = f"    {_ts()} Building libnastran.a (MIS library)..."
    print(msg); all_out.append(msg)
    ok, out = _build_mis_fort(build_mis, jobs, fflags)
    all_out.append(out)
    if not ok:
        for line in out.strip().split('\n')[-30:]:
            print(f"  {line}")
        msg = f"    {_ts()} [ERROR] MIS library build failed!"
        print(msg, file=sys.stderr)
        all_out.append(msg)
        return False, '\n'.join(all_out)
    msg = f"    {_ts()} libnastran.a built successfully ({build_mis / 'libnastran.a'})"
    print(msg); all_out.append(msg)

    # Stage 2: BD objects
    msg = f"    {_ts()} Compiling {len([f for f in SOURCE_BD.iterdir() if _is_fortran_src(f)])} Block Data files..."
    print(msg); all_out.append(msg)
    ok, out = _build_bd_fort(build_bd, jobs, fflags)
    all_out.append(out)
    if not ok:
        for line in out.strip().split('\n')[-20:]:
            print(f"  {line}")
        msg = f"    {_ts()} [ERROR] Block Data compilation failed!"
        print(msg, file=sys.stderr)
        all_out.append(msg)
        return False, '\n'.join(all_out)
    msg = f"    {_ts()} Block Data objects compiled ({build_bd}/)"
    print(msg); all_out.append(msg)

    # Stage 3: MDS executables
    msg = f"    {_ts()} Building NASTRAN executables..."
    print(msg); all_out.append(msg)
    ok, out = _build_mds_fort(build_mds, build_bd, build_mis, jobs, fflags)
    all_out.append(out)
    if not ok:
        for line in out.strip().split('\n')[-30:]:
            print(f"  {line}")
        msg = f"    {_ts()} [ERROR] MDS executables build failed!"
        print(msg, file=sys.stderr)
        all_out.append(msg)
        return False, '\n'.join(all_out)
    msg = f"    {_ts()} NASTRAN executables built successfully"
    print(msg); all_out.append(msg)

    # Build tag
    bin_dir = build_dir / 'bin'
    nastran_exe = bin_dir / 'nastran'
    _write_build_tag(build_dir, nastran_exe, clean)
    msg = f"    {_ts()} Build complete — {nastran_exe}"
    print(msg); all_out.append(msg)
    return True, '\n'.join(all_out)


def _build_mixed(build_dir: Path, f2c_state: dict, jobs: int,
                 fflags: str, cxxflags: str,
                 clean: bool, incremental: bool,
                 cpp_candidates_dir: Path | None = None,
                 prev_converted: set | None = None) -> tuple[bool, str]:
    """Mixed Fortran/C++ build — matches build_nastran95_cpp.py's _build_and_benchmark.

    Reads stem_status from the state dict.  PASS+WIP → .cpp, everything else → .f.
    *cpp_candidates_dir* defaults to ``build_dir / 'cpp_candidates'``.
    Returns (success, build_output).
    """
    stem_status = f2c_state.get('stem_status', {})

    # PASS+WIP set (keys like "mis/a42a8.f")
    pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}

    if clean and build_dir.exists():
        shutil.rmtree(build_dir)

    build_dir.mkdir(parents=True, exist_ok=True)
    _setup_build_dir(build_dir, cpp_candidates_dir=cpp_candidates_dir)

    cpp_candidates = cpp_candidates_dir or (build_dir / 'cpp_candidates')

    # ── Copy .cpp/.h for PASS+WIP, remove for others ──
    # Only remove .cpp/.h that are no longer part of pass_wip (or whose
    # target changed).  A PASS stem's .cpp symlink is left untouched so its
    # mtime stays older than the .o — re-linking every iteration refreshes
    # the symlink mtime and forces make to rebuild ALL .cpp each stem, which
    # defeats the incremental build.
    pass_stems = {Path(fname).stem for _, fname in
                  (s.split('/', 1) for s in pass_wip)}
    for sub in ('mis', 'mds', 'bd'):
        d = build_dir / sub
        d.mkdir(parents=True, exist_ok=True)
        for cpp in list(d.glob('*.cpp')):
            if cpp.stem not in pass_stems:
                cpp.unlink(missing_ok=True)
                # Also remove stale .d — it references the now-deleted .cpp
                (d / f'{cpp.stem}.d').unlink(missing_ok=True)
        for h in list(d.glob('*.h')):
            if h.stem not in pass_stems:
                h.unlink(missing_ok=True)

    for s in pass_wip:
        subdir, fname = s.split('/', 1)
        stem = Path(fname).stem
        for ext in ('.cpp', '.h'):
            src = (cpp_candidates / subdir / fname).with_suffix(ext)
            if not src.exists():
                src = cpp_candidates / subdir / f'{stem}{ext}'
            alt = cpp_candidates / f'{stem}{ext}'
            if alt.exists():
                src = alt
            if src.exists():
                dst = build_dir / subdir / f'{stem}{ext}'
                if _is_valid_link(dst, src):
                    continue
                _symlink_or_copy(src, dst)

    # ── Incremental: remove only WIP .o files ──
    if incremental:
        wip_stems = {s for s, st in stem_status.items() if st == 'WIP'}
        for s in wip_stems:
            subdir, fname = s.split('/', 1)
            stem = Path(fname).stem
            o = build_dir / subdir / f'{stem}.o'
            o.unlink(missing_ok=True)
    else:
        if prev_converted is not None:
            _clean_objects_changed(build_dir, prev_converted, pass_wip)
        else:
            _clean_objects(build_dir)

    _regenerate_makefiles(build_dir, pass_wip, fflags, cxxflags)

    # ── Build ──
    n_cpp = len(pass_wip)
    n_total = len(stem_status) if stem_status else 0
    print(f"    {_ts()} Mixed mode: {n_cpp} cpp, {n_total - n_cpp} fortran files ...")

    ok, build_output = _build_all_mixed(build_dir, jobs, fflags, cxxflags,
                                        incremental=incremental,
                                        converted=pass_wip,
                                        prev_converted=prev_converted)
    if not ok:
        return False, build_output

    # ── Build tag ──
    nastran_exe = build_dir / 'bin' / 'nastran'
    _write_build_tag(build_dir, nastran_exe, clean)
    return True, build_output


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description='NASTRAN-95 Unified Build (pure Fortran or mixed Fortran/C++)')
    parser.add_argument('--build-dir', '-b',
                        default=str(DEFAULT_BUILD_DIR),
                        help=f'Build directory (default: {DEFAULT_BUILD_DIR})')
    parser.add_argument('--jobs', '-j', type=int, default=cpu_count(),
                        help=f'Parallel jobs (default: {cpu_count()})')
    parser.add_argument('--clean', '-r', action='store_true',
                        help='Clean build directory before building')
    parser.add_argument('--mode', '-m', choices=['debug', 'release'],
                        default='debug',
                        help='Build mode: debug (-O0 -g) or release (-O2)')
    parser.add_argument('--f2c-state', metavar='PATH',
                        help='Path to f2c_state.json for mixed Fortran/C++ build')
    parser.add_argument('--incremental', '-i', action='store_true',
                        help='Only recompile WIP .o files (requires --f2c-state)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='Print build output to screen')
    args = parser.parse_args()

    if args.incremental and not args.f2c_state:
        parser.error("--incremental requires --f2c-state")

    fflags, cxxflags = _get_flags(args.mode)
    build_dir = Path(args.build_dir).resolve()

    if args.f2c_state:
        # ── Mixed Fortran/C++ mode ──
        state_path = Path(args.f2c_state).resolve()
        if not state_path.exists():
            print(f"{_ts()} [ERROR] f2c_state file not found: {state_path}", file=sys.stderr)
            sys.exit(1)
        f2c_state = json.loads(state_path.read_text())
        print(f"{_ts()} Mixed mode — state: {state_path}")
        # Determine cpp_candidates path: same dir as f2c_state, or parent's cpp_candidates/
        cb_cpp = state_path.parent / 'cpp_candidates'
        if not cb_cpp.exists():
            cb_cpp = build_dir.parent / 'cpp_candidates'
        if not cb_cpp.exists():
            cb_cpp = None
        ok, output = _build_mixed(build_dir, f2c_state, args.jobs,
                                  fflags, cxxflags, args.clean, args.incremental,
                                  cpp_candidates_dir=cb_cpp)
        if args.verbose:
            print(output)
        if not ok:
            print(f"{_ts()} [BUILD FAILED]", file=sys.stderr)
            sys.exit(1)
        print(f"{_C['green']}{_ts()} BUILD SUCCESS{_C['reset']} — {build_dir / 'bin' / 'nastran'}")
    else:
        # ── Pure Fortran mode ──
        print(f"{_ts()} Pure Fortran mode")
        ok, build_output = _build_fort(build_dir, args.jobs, fflags, args.clean)
        if args.verbose:
            print(build_output)
        if not ok:
            sys.exit(1)
        print(f"{_C['green']}{_ts()} BUILD SUCCESS{_C['reset']} — {build_dir / 'bin' / 'nastran'}")


# ── EDD benchmark hooks ───────────────────────────────────────
# This corpus's benchmark suite needs flags no other corpus uses.  Declaring
# them HERE is the point of the hook contract (edd/bench_hooks.py): the EDD
# harness must not know any corpus's specifics, so it previously branched on
# this file's *name* to add them.  Same argv shape as the convention default,
# plus this suite's own per-test budget and retry count.

def bench_argv(env):
    """See edd.bench_hooks — the convention shape plus NASTRAN's own knobs."""
    argv = ['-x', str(env.exe), '--timeout', str(env.timeout)]
    if env.origin_dir is not None:
        argv += ['--baseline', str(env.origin_dir)]
    if env.keep_going:
        argv += ['-k']
    argv += ['--max-test-time', '30', '--retry', '3']
    return argv


if __name__ == '__main__':
    main()


def _stem_compiled_as_cpp(build_dir: Path, stem: str,
                          cpp_candidates: Path | None = None) -> bool:
    """Did *stem* build from its .cpp in this tree?

    NASTRAN-95 has no overlay: ``_gen_*_makefile`` writes explicit .f/.cpp
    lists into ``mis/``, ``mds/``, ``bd/`` and builds in place.  A stem is
    compiled as C++ when its ``.cpp`` is present in one of those directories
    and its object exists and is no older than the candidate source.

    The harness used to hardcode MYSTRAN's ``src_overlay/Source`` layout and
    treat its absence as "not applicable -> verified"; NASTRAN-95 has no
    ``src_overlay`` at all, so for it that guard never checked anything.
    """
    subdirs = ('mis', 'mds', 'bd', '.')
    name = Path(stem).stem
    cpp = None
    for sub in subdirs:
        d = build_dir / sub
        cand_cpp = d / f'{name}.cpp'
        if cand_cpp.is_file():
            cpp = cand_cpp
            break
    if cpp is None:
        return False
    objs = [o for o in build_dir.rglob(f'{name}.cpp.o')]
    if not objs:
        objs = [o for o in build_dir.rglob(f'{name}.o')]
        if not objs:
            return False
    if cpp_candidates is not None:
        src = cpp_candidates / Path(stem).parent / f'{name}.cpp'
        if src.is_file() and max(o.stat().st_mtime for o in objs) < src.stat().st_mtime:
            return False
    return True
