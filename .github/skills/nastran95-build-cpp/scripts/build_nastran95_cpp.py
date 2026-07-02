#!/usr/bin/env python3
"""
NASTRAN-95 Incremental C++ Conversion & Build Script
=====================================================
1. Scans all .f files in NASTRAN-95/source/{mis,mds,bd}/
2. Converts ALL .f → .cpp using deepf2c pipeline (one batch)
3. Incrementally replaces .f with .cpp — one file at a time:
   — build with the .cpp version  →  run benchmark
   — if both pass: keep .cpp;  if fail: revert to .f, log reason
4. Logs fallback reasons to build_test/f2c_log/

Usage:
    pypy3 scripts/build_nastran95_cpp.py                    # Full run (debug)
    pypy3 scripts/build_nastran95_cpp.py --mode release     # Release build
    pypy3 scripts/build_nastran95_cpp.py --mode debug       # Debug build (default)

Usage:
    pypy3 scripts/build_nastran95_cpp.py                    # Full run
    pypy3 scripts/build_nastran95_cpp.py --clean            # Fresh start
    pypy3 scripts/build_nastran95_cpp.py --jobs 8           # Parallel build
    pypy3 scripts/build_nastran95_cpp.py --resume           # Resume from last progress
    pypy3 scripts/build_nastran95_cpp.py --dry-run          # Show what would happen
    pypy3 scripts/build_nastran95_cpp.py --copilot          # Auto-fix failures via copilot

Workflow:
  Phase 1  — scan → .f files set
  Phase 2  — deepf2c pipeline → .cpp/.h  (one batch; fallback .h for failures)
  Phase 3  — per-file: build with .cpp → benchmark → keep or revert
"""

import sys
import shutil
import subprocess
import argparse
import json
import hashlib
import time
import os
from pathlib import Path
from os import cpu_count

# ── Paths ──────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
SOURCE_MIS   = NASTRAN_ROOT / 'source' / 'mis'
SOURCE_MDS   = NASTRAN_ROOT / 'source' / 'mds'
SOURCE_BD    = NASTRAN_ROOT / 'source' / 'bd'

# ── Copilot environment (loaded from prompt.json) ──────────
def _load_copilot_env() -> dict:
    """Load copilot environment variables from prompt.json (copilot_env node)."""
    pj = json.loads((PROJECT_ROOT / 'prompt.json').read_text())
    return dict(pj.get('copilot_env', {}))

COPILOT_ENV = _load_copilot_env()

BENCHMARK_SCRIPT = (
    PROJECT_ROOT / '.github' / 'skills' / 'nastran95-benchmark'
    / 'scripts' / 'benchmark.py')
RUN_PIPELINE = PROJECT_ROOT / 'run_pipeline.py'

DEFAULT_BUILD_DIR = PROJECT_ROOT / 'build_nastran' / 'nastran_cpp'

# ── Compiler flags (computed per-mode) ─────────────────────────
def _get_flags(mode: str) -> tuple[str, str]:
    # Return (fflags, cxxflags) for the given build mode.
    if mode == "release":
        fflags = ' '.join([
            '-O2 -w', '-fno-range-check', '-fno-automatic', '-fcray-pointer',
            '-fallow-argument-mismatch', '-fallow-invalid-boz',
        ])
        cxxflags = ' '.join([
            '-std=c++17', '-O2',
        ])
    else:  # debug
        fflags = ' '.join([
            '-g -w', '-fno-range-check', '-fno-automatic', '-fcray-pointer',
            '-fallow-argument-mismatch', '-fallow-invalid-boz',
        ])
        cxxflags = ' '.join([
            '-std=c++17', '-O0', '-g',
        ])
    return fflags, cxxflags

# Runtime include paths for generated C++
RUNTIME_DIR = PROJECT_ROOT / 'src'

# ── ANSI colors ────────────────────────────────────────────────
_C = {
    'green': '\033[32m',
    'red': '\033[31m',
    'yellow': '\033[33m',
    'cyan': '\033[36m',
    'bold': '\033[1m',
    'reset': '\033[0m',
}


# ═══════════════════════════════════════════════════════════════
# Phase 1 — Scan
# ═══════════════════════════════════════════════════════════════

def scan_sources() -> list[Path]:
    """Return all .f source files, sorted by path."""
    sources: list[Path] = []
    for d in (SOURCE_MIS, SOURCE_MDS, SOURCE_BD):
        for f in sorted(d.glob('*.f')):
            sources.append(f)
    return sources


# ═══════════════════════════════════════════════════════════════
# Phase 2 — Conversion (deepf2c pipeline)
# ═══════════════════════════════════════════════════════════════

def run_pipeline(sources: list[Path], output_dir: Path, jobs: int) -> Path:
    """Convert ALL .f files to C++ in one batch via run_pipeline.py.
    
    Returns the path to the pipeline log file.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"[CONVERT] Running deepf2c pipeline on {len(sources)} source files ...")
    cmd = [
        sys.executable, str(RUN_PIPELINE),
        '--to-step', 'generate',
        # Match NASTRAN Fortran build: gfortran, default integer/real sizes.
        '--fc', 'gfortran',
        '--output-dir', str(output_dir),
        '--include-dir', str(SOURCE_MIS),
        '--include-dir', str(SOURCE_MDS),
        '--include-dir', str(SOURCE_BD),
        '--force',
    ] + [str(s) for s in sources]
    # Pipeline output is verbose; capture only last lines on error
    proc = subprocess.run(
        cmd, capture_output=True, text=True, timeout=1800)
    log_path = output_dir.parent / 'pipeline.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(
        f"# deepf2c pipeline log\n"
        f"# {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"# command: {' '.join(cmd)}\n"
        f"# return code: {proc.returncode}\n\n"
        f"=== STDOUT ===\n{proc.stdout}\n\n"
        f"=== STDERR ===\n{proc.stderr}\n")
    if proc.returncode != 0:
        print(f"[CONVERT] Pipeline failed! Full output written to {log_path}")
        sys.exit(1)
    print(f"[CONVERT] Pipeline complete — Full output written to {log_path}/")
    # Return the log path so we can parse it for [FAIL] markers
    return log_path


def _parse_pipeline_failures(pipeline_log: Path) -> set[str]:
    """Parse pipeline log for [FAIL] markers and return set of failed stems."""
    failed: set[str] = set()
    if not pipeline_log.exists():
        return failed
    for line in pipeline_log.read_text().splitlines():
        line = line.strip()
        if line.startswith('[FAIL]'):
            # Extract the file path: "[FAIL] /path/to/file.f"
            parts = line.split()
            if len(parts) >= 2:
                failed.add(Path(parts[1]).stem)
    return failed


def _source_map(sources: list[Path]) -> dict[str, str]:
    """Build {stem: subdir_name} from source paths.
    
    Used to organize pipeline output into cpp_candidates/{mis,mds,bd}/.
    """
    m: dict[str, str] = {}
    for src in sources:
        m[src.stem] = src.parent.name
    return m


def organize_pipeline_output(cpp_candidates: Path, source_map: dict[str, str]) -> None:
    """Move flat pipeline output into cpp_candidates/{mis,mds,bd}/ subdirs."""
    for subname in ('mis', 'mds', 'bd'):
        (cpp_candidates / subname).mkdir(parents=True, exist_ok=True)
    # Also copy common_blocks to root (shared)
    for f in list(cpp_candidates.iterdir()):
        if f.suffix not in ('.cpp', '.h') or f.parent != cpp_candidates:
            continue
        stem = f.stem
        if stem in source_map:
            sub = source_map[stem]
            dst = cpp_candidates / sub / f.name
            if not dst.exists():
                shutil.move(str(f), str(dst))
        # common_blocks stays at root level


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Build directory setup
# ═══════════════════════════════════════════════════════════════

def setup_build_dir(build_dir: Path) -> None:
    """Create build/{mis,mds,bd}/ with symlinks to ALL source files.
    
    Symlinks everything from each source directory (.f, .com, .inc, etc.)
    matching build_nastran95_fort.py.  No .cpp/.h copies — those are added
    one by one during incremental testing from cpp_candidates/.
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
            dst = d / item.name
            if not dst.exists():
                dst.symlink_to(item.resolve())
    (build_dir / 'bin').mkdir(parents=True, exist_ok=True)

    # Always copy common_blocks.h/cpp to build root (needed for all builds)
    cpp_candidates = build_dir / 'cpp_candidates'
    for shared_name in ('common_blocks.h', 'common_blocks.cpp'):
        src = cpp_candidates / shared_name
        if src.exists():
            shutil.copy2(str(src), str(build_dir / shared_name))


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Makefile generation (mixed .f / .cpp)
# ═══════════════════════════════════════════════════════════════

def _gen_root_makefile(build_dir: Path, cxxflags: str) -> str:
    """Root Makefile: build libfcom.so from common_blocks.cpp."""
    bin_dir = build_dir / 'bin'
    pch = _pch_rule_make(build_dir, default_goal='all')
    return f"""# Root Makefile — COMMON block shared library
DELETE = rm -f
CXX = g++
CXXFLAGS += {cxxflags} -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -fPIC
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_dir}
BIN_DIR = {bin_dir}

{pch}.SUFFIXES:
.PHONY: all clean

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
"""


def _pch_rule_make(build_dir: Path, default_goal: str = 'all') -> str:
    """Return Makefile rules for precompiled header (PCH).

    GCC automatically uses ``common.h.gch`` when ``#include \"runtime/common.h\"``
    finds ``$(BUILD_DIR)/runtime/common.h`` before the source tree copy.

    ``default_goal`` sets ``.DEFAULT_GOAL`` so that ``make`` (without an explicit
    target) picks the intended default even though the PCH rules appear first.
    """
    rt_dir = RUNTIME_DIR
    return f"""# ── Precompiled header (Eigen/Dense is large) ──
.DEFAULT_GOAL := {default_goal}
PCH = $(BUILD_DIR)/runtime/common.h.gch

$(BUILD_DIR)/runtime/common.h: {rt_dir}/runtime/common.h
\t@mkdir -p $(@D)
\tcp $< $@

$(PCH): $(BUILD_DIR)/runtime/common.h
\t$(CXX) $(CXXFLAGS) -x c++-header -c $(RUNTIME_DIR)/runtime/common.h -o $@

"""


def _gen_mis_makefile(build_mis: Path, converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for MIS library with explicit .f/.cpp lists."""
    all_stems = sorted({p.stem for p in build_mis.glob('*.f')})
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

    pch_rule = _pch_rule_make(build_mis.parent, default_goal='default')

    return f"""# MIS Library Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates -lstdc++
AR = ar
MOD = cr
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mis.parent}

ALL_OBJS = {' '.join(all_objs)}

{pch_rule}default: libnastran.a
all: libnastran.a

libnastran.a: $(ALL_OBJS)
\t$(AR) $(MOD) -o $@ $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) libnastran.a
clean:
\t-$(DELETE) *.o
"""


def _gen_bd_makefile(build_bd: Path, converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for Block Data objects — explicit source paths."""
    all_stems = sorted({p.stem for p in build_bd.glob('*.f')})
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

    all_objs = []
    for s in all_stems:
        all_objs.append(f'{s}.o')

    pch_rule = _pch_rule_make(build_bd.parent, default_goal='default')

    return f"""# BD Archive Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates
AR = ar
MOD = cr
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_bd.parent}

ALL_OBJS = {' '.join(sorted(set(all_objs)))}

{pch_rule}default: all
all: $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) libbd.a
clean:
\t-$(DELETE) *.o
"""


def _gen_mds_makefile(build_mds: Path, build_bd: Path, build_mis: Path,
                      converted: set[str], fflags: str, cxxflags: str) -> str:
    """Makefile for MDS executables — mixed Fortran / C++."""
    all_stems = sorted({p.stem for p in build_mds.glob('*.f')})
    f_list  = [f'{s}.f' for s in all_stems if s not in converted]
    cpp_list = [f'{s}.cpp' for s in all_stems
                if s in converted and (build_mds / f'{s}.cpp').exists()]

    # Helper: all objects (both Fortran and C++)
    all_objs_local = []
    for s in all_stems:
        all_objs_local.append(f'{s}.o')

    # BD objects — prefixed with ../bd/ since make runs from build_mds/
    bd_objs = sorted(
        f'../bd/{p.stem}.o' for p in build_bd.glob('*.f')
        if p.stem not in converted or not (build_bd / f'{p.stem}.cpp').exists()
    )
    bd_cpp_objs = sorted(
        f'../bd/{p.stem}.o' for p in build_bd.glob('*.f')
        if p.stem in converted and (build_bd / f'{p.stem}.cpp').exists()
    )

    # Build rules (pattern-based for Fortran, explicit for C++)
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

    # nastran_objs — the hand-picked list of required objects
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

    pch_rule = _pch_rule_make(build_mds.parent, default_goal='default')

    # If any C++ objects are linked in, add -lstdc++ for the final link
    has_cxx = bool(converted)
    ldflags = '-lstdc++' if has_cxx else ''
    fcomlib = '-L$(BUILD_DIR)/bin -lfcom -Wl,-rpath,$(BUILD_DIR)/bin'

    return f"""# MDS Executables Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(BUILD_DIR) -I$(RUNTIME_DIR) -I$(RUNTIME_DIR)/runtime -I$(BUILD_DIR)/cpp_candidates
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mds.parent}
NASTTRAN_OBJS = {' '.join(nastran_objs)}
BD_OBJS = {all_bd_objs}
LIBNASTRAN = {lib_path}
LDFLAGS = {ldflags}
FCOMLIB = {fcomlib}

{pch_rule}default: nastran
all: nastran chkfil ff nastplot

nastran: nastran.f90 $(NASTTRAN_OBJS) $(BD_OBJS) text77.o
\t$(FC) $(FFLAGS) -o $@ $< $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(LIBNASTRAN) $(FCOMLIB) $(LDFLAGS)

chkfil: chkfil.f
\t$(FC) $(FFLAGS) -o $@ $<

ff: ff.f dbmstf.o dummy.o k2b.o khrbcd.o khrfn1.o errtrc.o cputim.o waltim.o
\t$(FC) $(FFLAGS) -o $@ $< dbmstf.o dummy.o k2b.o khrbcd.o khrfn1.o errtrc.o cputim.o waltim.o $(LIBNASTRAN) $(FCOMLIB) $(LDFLAGS)

nastplot: nastplot.f
\t$(FC) $(FFLAGS) -o $@ $<

{rules_f}

{rules_cpp}

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) nastran chkfil ff nastplot
clean:
\t-$(DELETE) *.o
"""


def regenerate_makefiles(build_dir: Path, converted: set[str], fflags: str, cxxflags: str) -> None:
    """Write Makefiles for root, mis/, bd/, mds/ with current converted set.

    *converted* may contain relative-path keys (``"mis/sdr1a"``) or bare stems
    (``"sdr1a"``).  The Makefiles compare against bare stems, so the prefix is
    stripped automatically.
    """
    # Normalize: strip subdir/ prefix and .f extension — Makefiles compare against bare stems.
    bare_stems = {Path(s.split('/')[-1]).stem for s in converted}
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'

    # Ensure $(BUILD_DIR)/runtime/common.h exists (for precompiled header)
    rt_src = RUNTIME_DIR / 'runtime' / 'common.h'
    rt_dst = build_dir / 'runtime' / 'common.h'
    rt_dst.parent.mkdir(parents=True, exist_ok=True)
    if rt_src.exists() and (not rt_dst.exists() or
                            rt_src.stat().st_mtime > rt_dst.stat().st_mtime):
        shutil.copy2(str(rt_src), str(rt_dst))

    (build_dir / 'Makefile').write_text(
        _gen_root_makefile(build_dir, cxxflags))
    (build_mis / 'Makefile').write_text(
        _gen_mis_makefile(build_mis, bare_stems, fflags, cxxflags))
    (build_bd / 'Makefile').write_text(
        _gen_bd_makefile(build_bd, bare_stems, fflags, cxxflags))
    (build_mds / 'Makefile').write_text(
        _gen_mds_makefile(build_mds, build_bd, build_mis, bare_stems, fflags, cxxflags))


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Build
# ═══════════════════════════════════════════════════════════════

def build_all(build_dir: Path, jobs: int, fflags: str = '', cxxflags: str = '',
              incremental: bool = False) -> tuple[bool, str]:
    """Build root (libfcom.so) + MIS library + BD objects + MDS executables.

    When *incremental* is True, only .o files for the current WIP stems are
    removed (the caller must do this before calling).  All other .o files
    are preserved so that make can skip them, dramatically speeding up
    per-file testing.

    Returns (success, full_build_output).  No output is printed to screen."""
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'
    build_bin = build_dir / 'bin'

    # Full build: clean all objects for a fresh start.
    # Incremental: only the caller's WIP .o files were removed; make reuses the rest.
    if not incremental:
        _clean_objects(build_dir)

    parts: list[str] = []

    # ── Root: libfcom.so (COMMON block shared library) ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_dir, capture_output=True, text=True)
    err = result.stdout + result.stderr
    parts.append(f"=== Root build (libfcom.so) ===\n{err}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── MIS library ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_mis, capture_output=True, text=True)
    err = result.stdout + result.stderr
    parts.append(f"=== MIS build ===\n{err}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── BD objects ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1'],
        cwd=build_bd, capture_output=True, text=True)
    err = result.stdout + result.stderr
    parts.append(f"=== BD build ===\n{err}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── MDS executables ──
    result = subprocess.run(
        ['make', '-j', str(jobs), 'VERBOSE=1', 'all'],
        cwd=build_mds, capture_output=True, text=True)
    err = result.stdout + result.stderr
    parts.append(f"=== MDS build ===\n{err}")
    if result.returncode != 0:
        return False, '\n\n'.join(parts)

    # ── Install executables and shared library ──
    build_bin.mkdir(parents=True, exist_ok=True)
    for exe in ('nastran', 'chkfil', 'ff', 'nastplot'):
        src = build_mds / exe
        if src.exists():
            tmp = build_bin / f'{exe}.tmp'
            shutil.copy2(str(src), str(tmp))
            os.replace(str(tmp), str(build_bin / exe))
    # Install libfcom.so so nastran can find it at runtime
    libfcom_src = build_dir / 'libfcom.so'
    if libfcom_src.exists():
        tmp = build_bin / 'libfcom.so.tmp'
        shutil.copy2(str(libfcom_src), str(tmp))
        os.replace(str(tmp), str(build_bin / 'libfcom.so'))
    return True, '\n\n'.join(parts)


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Benchmark
# ═══════════════════════════════════════════════════════════════

def run_benchmark(build_dir: Path) -> tuple[bool, str, str]:
    """Run the NASTRAN verification benchmark.

    Returns (passed, output_summary, failure_details).
    failure_details includes per-test timing and classifications
    (TIMEOUT / SLOW / CRASHED / FAIL) when available.
    """
    cmd = [
        sys.executable, str(BENCHMARK_SCRIPT),
        '--build-dir', str(build_dir),
        '--timeout', '10',
        '--max-test-time', '30',
    ]
    # benchmark.py handles per-test timeouts internally (--timeout 60).
    # Outer timeout is generous: 132 tests × 75s margin = ~9900s
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60,
            cwd=PROJECT_ROOT)
        output = proc.stdout + '\n' + proc.stderr
    except subprocess.TimeoutExpired as exc:
        # Kill the hung process tree so orphan nastran processes don't
        # hold build_bin/nastran busy (ETXTBUSY) on the next build
        if exc.stdout:
            output = exc.stdout
        else:
            output = ''
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass
        return (False,
                '[BUILD_TIMEOUT] Benchmark suite exceeded 60s total\n'
                f'{output}',
                'TIMEOUT: benchmark suite total time exceeded 60s')
    passed = False
    failure_details = ''
    # Collect failure lines from anywhere in the output (CRASHED, TIMEOUT,
    # SLOW, FAIL lines appear in the per-test output and in the summary).
    fail_lines = []
    for line in output.splitlines():
        stripped = line.strip()
        if (stripped.startswith('TIMEOUT') or stripped.startswith('SLOW')
                or stripped.startswith('CRASHED') or stripped.startswith('FAIL')):
            fail_lines.append(stripped)
    if fail_lines:
        failure_details = '; '.join(fail_lines)
    # Parse FAIL count from the summary lines (e.g. "  FAIL:       129")
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith('FAIL:') or stripped.startswith('FAIL '):
            # "FAIL: 129" or "FAIL 129"
            parts = stripped.split()
            # parts[0] is "FAIL:" or "FAIL", try parts[1] as count
            for part in parts[1:]:
                try:
                    fail_count = int(part)
                    passed = (fail_count == 0)
                    break
                except ValueError:
                    continue
            break
    # If no FAIL: line found, fall back to exit code
    if not fail_lines and not any('FAIL:' in l or 'FAIL ' in l for l in output.splitlines()):
        passed = (proc.returncode == 0)
    # Ensure failure_details is non-empty when benchmark failed
    if not passed and not failure_details:
        failure_details = 'BENCHMARK_FAIL (unknown reason)'
    return passed, output, failure_details


def _parse_benchmark_counts(output: str) -> dict:
    """Parse benchmark output into categorized counts.

    Returns dict with keys: total, p, diff, timeout, crash.
    p = passed test cases, diff = output mismatch, timeout = TIMEOUT+SLOW,
    crash = CRASHED.
    """
    result = {'total': 0, 'p': 0, 'diff': 0, 'timeout': 0, 'crash': 0}

    # Parse summary: "PASS: N", "FAIL: N", "TOTAL: N" etc.
    summary_counts: dict[str, int] = {}
    for line in output.splitlines():
        stripped = line.strip()
        for key in ('PASS:', 'FAIL:', 'TOTAL:'):
            if stripped.startswith(key):
                try:
                    summary_counts[key.rstrip(':')] = int(stripped.split()[1])
                except (IndexError, ValueError):
                    pass
                break

    total = summary_counts.get('TOTAL', 0)
    result['total'] = total

    # Categorize per-test result lines from the benchmark output.
    # Lines look like:
    #   "CRASHED(exit=-8) (0.4s)"       → crash
    #   "TIMEOUT (0.4s)"               → timeout
    #   "SLOW (0.4s > 30s)"            → timeout
    #   "FAIL (0.4s)"                  → diff
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith('TIMEOUT'):
            result['timeout'] += 1
        elif stripped.startswith('SLOW'):
            result['timeout'] += 1
        elif stripped.startswith('CRASHED'):
            result['crash'] += 1
        elif stripped.startswith('FAIL (') or stripped.startswith('FAIL\t') or stripped == 'FAIL':
            result['diff'] += 1

    # If no per-test lines parsed but total>0, derive from summary
    if result['p'] == 0 and result['diff'] == 0 and result['timeout'] == 0 and result['crash'] == 0:
        n_fail = summary_counts.get('FAIL', 0)
        result['p'] = total - n_fail
        # Cannot split fail into diff/timeout/crash — put all in diff
        result['diff'] = n_fail
    else:
        result['p'] = total - result['diff'] - result['timeout'] - result['crash']

    return result


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Incremental test (one file at a time)
# ═══════════════════════════════════════════════════════════════

def _run_copilot(stem: str, subdir: str, status: str, build_dir: Path) -> int:
    """Invoke copilot to diagnose and fix a build/benchmark failure.

    Reads the prompt from prompt.json (``nastran`` node), formats it with
    ``{key}`` (e.g. "mis/adri"), and runs ``copilot --allow-all-tools --resume -p``
    with the same environment as loop.py / loop_nastran.py.

    Returns the copilot subprocess return code (0 = fix applied, non-zero = gave up).
    """
    prompt_json = json.loads((PROJECT_ROOT / 'prompt.json').read_text())
    key = f"{subdir}/{stem}"
    prompt = '\n'.join(prompt_json['nastran']).format(key=key)
    env = {**os.environ, **COPILOT_ENV}
    cmd = ["copilot", "--allow-all-tools", "--resume", "-p", prompt]
    print(f"    [{_C['cyan']}copilot{_C['reset']}] Invoking nastran-debug skill for {key} ...")
    print(f"      {' '.join(cmd)}")
    proc = subprocess.run(cmd, env=env, cwd=PROJECT_ROOT)
    result = 'PASS' if proc.returncode == 0 else 'FAIL'
    print(f"    [{_C['cyan']}copilot{_C['reset']}] Result: {result}")
    return proc.returncode


def _reconvert_all(all_stems: set[str], cpp_candidates: Path, build_dir: Path) -> bool:
    """Re-run the deepf2c pipeline on ALL currently-converted files (copilot may
    have changed the transpiler or runtime).  *all_stems* contains relative-path
    keys with full filenames (e.g. ``\"mis/a42a8.f\"``).  Copies regenerated
    .cpp/.h into the build dir for EVERY stem in *all_stems*, so that previous
    successes also benefit from the latest deepf2c.

    Returns True if the pipeline succeeded for all files, False if any failed.
    """
    if not all_stems:
        print(f"    {_C['yellow']}[reconvert]{_C['reset']} Nothing to reconvert")
        return True

    stems_list = sorted(all_stems)
    src_files: list[Path] = []
    for s in stems_list:
        # s is a relative-path key like "mis/a42a8.f"
        subdir, fname = s.split('/', 1)
        stem = Path(fname).stem
        for base in (SOURCE_MIS, SOURCE_MDS, SOURCE_BD):
            p = base / fname
            if p.exists():
                src_files.append(p)
                break

    if not src_files:
        print(f"    {_C['yellow']}[reconvert]{_C['reset']} No .f sources found — skipping")
        return True

    print(f"    {_C['cyan']}[reconvert]{_C['reset']} Re-running pipeline on {len(src_files)} files ...")
    cmd = [
        sys.executable, str(RUN_PIPELINE),
        '--to-step', 'generate',
        '--fc', 'gfortran',
        '--output-dir', str(cpp_candidates),
        '--include-dir', str(SOURCE_MIS),
        '--include-dir', str(SOURCE_MDS),
        '--include-dir', str(SOURCE_BD),
        '--force',
    ] + [str(s) for s in src_files]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, cwd=PROJECT_ROOT)
    ok = proc.returncode == 0

    # Copy all regenerated .cpp/.h into build dir
    for s in stems_list:
        subdir, fname = s.split('/', 1)
        stem = Path(fname).stem
        for ext in ('.cpp', '.h'):
            # Try flat cpp_candidates first (pipeline may not organize)
            src = cpp_candidates / f'{stem}{ext}'
            if not src.exists():
                src = cpp_candidates / subdir / f'{stem}{ext}'
            if src.exists():
                shutil.copy2(str(src), str(build_dir / subdir / f'{stem}{ext}'))

    if not ok:
        print(f"    {_C['red']}[reconvert]{_C['reset']} Pipeline failed")
        print(f"      {proc.stderr[:300]}")
    else:
        print(f"    {_C['green']}[reconvert]{_C['reset']} OK — {len(src_files)} files updated")
    return ok


def _clean_objects(build_dir: Path) -> None:
    """Delete all .o files from root, mis/, bd/, mds/ to force clean rebuild."""
    for sub in ('', 'mis', 'bd', 'mds'):
        d = build_dir / sub
        for o in d.glob('*.o'):
            o.unlink(missing_ok=True)


def _clean_cpp_h(build_dir: Path) -> None:
    """Remove all .cpp/.h files from the build subdirs (fallback to .f symlinks)."""
    for sub in ('mis', 'mds', 'bd'):
        d = build_dir / sub
        for f in list(d.glob('*.cpp')) + list(d.glob('*.h')):
            f.unlink(missing_ok=True)


def _per_file_test_stem(stem: str, subdir: str, build_dir: Path, cpp_candidates: Path,
                        converted: set[str], jobs: int,
                        fflags: str, cxxflags: str,
                        copilot: bool = False) -> dict:
    """Test a single file as .cpp: copy from cpp_candidates → build, compile, benchmark.

    When *copilot* is True, any build or benchmark failure triggers copilot
    (nastran-debug skill) to attempt an automatic fix.  After copilot returns,
    the build + benchmark cycle is retried.  This repeats until success or
    copilot exits with non-zero (gave up).

    Returns a dict:
      passed, status, reason, build_log_path, test_log_path,
      build_time, build_hash, benchmark_time, fail_details
    On failure (and copilot=False) the .cpp/.h are removed so the .f symlink is used.
    """
    src_cpp = cpp_candidates / subdir / f'{stem}.cpp'
    src_h   = cpp_candidates / subdir / f'{stem}.h'
    dst_cpp = build_dir / subdir / f'{stem}.cpp'
    dst_h   = build_dir / subdir / f'{stem}.h'
    shutil.copy2(str(src_cpp), str(dst_cpp))
    if src_h.exists():
        shutil.copy2(str(src_h), str(dst_h))

    test_set = converted | {stem}
    regenerate_makefiles(build_dir, test_set, fflags, cxxflags)

    log_dir = build_dir / 'f2c_log'
    (log_dir / subdir).mkdir(parents=True, exist_ok=True)
    build_log = log_dir / subdir / f'{stem}.log'
    test_log  = log_dir / subdir / f'{stem}_test.log'

    # ── Retry loop (only for copilot mode) ──
    max_attempts = 20 if copilot else 1
    for attempt in range(1, max_attempts + 1):
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        nastran_exe = build_dir / 'bin' / 'nastran'

        print(f"    building with {stem}.cpp (attempt {attempt}) ...", end=' ', flush=True)

        # ── Build ──
        _build_start = time.monotonic()
        ok, build_output = build_all(build_dir, jobs, fflags, cxxflags)
        _build_elapsed = time.monotonic() - _build_start
        build_log.write_text(build_output)

        if not ok:
            print(f"{_C['red']}BUILD FAILED{_C['reset']} ({_build_elapsed:.1f}s)")
            if copilot and attempt < max_attempts:
                rc = _run_copilot(stem, subdir, 'BUILD_FAIL', build_dir)
                if rc != 0:
                    print(f"    copilot gave up — removing {stem}.cpp")
                    dst_cpp.unlink(missing_ok=True)
                    if dst_h.exists():
                        dst_h.unlink()
                    return {
                        'stem': stem, 'subdir': subdir,
                        'passed': False, 'status': 'BUILD_FAIL',
                        'reason': 'copilot could not fix build',
                        'build_log_path': str(build_log), 'test_log_path': '',
                        'build_time': now, 'build_hash': '',
                        'benchmark_time': '', 'fail_details': '',
                    }
                # Re-convert all converted files (copilot may have changed deepf2c)
                _reconvert_all(converted | {stem}, cpp_candidates, build_dir)
                # Re-write Makefiles in case files were just converted
                regenerate_makefiles(build_dir, test_set, fflags, cxxflags)
                continue
            # No copilot — remove .cpp and report failure
            dst_cpp.unlink(missing_ok=True)
            if dst_h.exists():
                dst_h.unlink()
            return {
                'stem': stem, 'subdir': subdir,
                'passed': False, 'status': 'BUILD_FAIL',
                'reason': str(build_log),
                'build_log_path': str(build_log), 'test_log_path': '',
                'build_time': now, 'build_hash': '',
                'benchmark_time': '', 'fail_details': '',
            }

        build_hash = _file_sha256(nastran_exe) if nastran_exe.exists() else ''
        _n_cpp = len(converted) + (0 if stem in converted else 1)
        print(f"{_C['green']}BUILD OK{_C['reset']}  ({_build_elapsed:.1f}s, cpp={_n_cpp})")

        # ── Benchmark ──
        print("    benchmark ...", end=' ', flush=True)
        bench_start = time.monotonic()
        passed, test_output, fail_details = run_benchmark(build_dir)
        bench_elapsed = time.monotonic() - bench_start
        bench_time = f"{bench_elapsed:.1f}s"
        test_log.write_text(test_output)

        if passed:
            print(f"{_C['green']}PASS{_C['reset']} ({bench_time})")
            return {
                'stem': stem, 'subdir': subdir,
                'passed': True, 'status': 'PASS',
                'reason': '',
                'build_log_path': '', 'test_log_path': '',
                'build_time': now, 'build_hash': build_hash,
                'benchmark_time': bench_time, 'fail_details': '',
            }

        # ── Benchmark failed ──
        if fail_details:
            first = fail_details.split(';')[0].strip()
            if first.startswith('TIMEOUT'):
                status = 'TIMEOUT'
                print(f"{_C['yellow']}TIMEOUT{_C['reset']} ({bench_time})")
            elif first.startswith('SLOW'):
                status = 'SLOW'
                print(f"{_C['yellow']}TOO SLOW{_C['reset']} ({bench_time})")
            elif first.startswith('CRASHED'):
                status = 'CRASHED'
                print(f"{_C['red']}CRASHED{_C['reset']} ({bench_time})")
            else:
                status = 'BENCHMARK_FAIL'
                print(f"{_C['yellow']}BENCHMARK FAILED{_C['reset']} ({bench_time})")
        else:
            status = 'BENCHMARK_FAIL'
            print(f"{_C['yellow']}BENCHMARK FAILED{_C['reset']} ({bench_time})")
            fail_details = ''

        # ── Copilot retry ──
        if copilot and attempt < max_attempts:
            rc = _run_copilot(stem, subdir, status, build_dir)
            if rc == 0:
                _reconvert_all(converted | {stem}, cpp_candidates, build_dir)
                test_set = converted | {stem}
                regenerate_makefiles(build_dir, test_set, fflags, cxxflags)
                print(f"    retrying {stem}.cpp after copilot fix ...")
                continue
            else:
                print(f"    copilot gave up — removing {stem}.cpp")

        # No more retries — remove .cpp/.h and report failure
        dst_cpp.unlink(missing_ok=True)
        if dst_h.exists():
            dst_h.unlink()
        return {
            'stem': stem, 'subdir': subdir,
            'passed': False, 'status': status,
            'reason': fail_details,
            'build_log_path': '', 'test_log_path': str(test_log),
            'build_time': now, 'build_hash': build_hash,
            'benchmark_time': bench_time, 'fail_details': fail_details,
        }

    # Exhausted max_attempts without success
    dst_cpp.unlink(missing_ok=True)
    if dst_h.exists():
        dst_h.unlink()
    return {
        'stem': stem, 'subdir': subdir,
        'passed': False, 'status': 'MAX_RETRIES',
        'reason': f'Exceeded {max_attempts} copilot retries',
        'build_log_path': '', 'test_log_path': '',
        'build_time': now, 'build_hash': '',
        'benchmark_time': '', 'fail_details': '',
    }


def _build_and_benchmark(pass_wip_stems: set[str],
                        cpp_candidates: Path, build_dir: Path,
                        fflags: str, cxxflags: str, jobs: int,
                        incremental: bool = False) -> tuple[bool, str, str, float]:
    """Build all PASS+WIP as .cpp (rest as .f), run benchmark.

    *pass_wip_stems* contains relative-path keys (e.g. ``"mis/a42a8"``).
    See :func:`incremental_test` for details.

    - Copies .cpp/.h for every stem in *pass_wip_stems* from cpp_candidates → build dir.
    - Removes .cpp/.h for stems NOT in pass_wip_stems (revert to .f symlink).
    - Regenerates Makefiles, builds, runs benchmark.
    - When *incremental* is True, only deletes .o files for WIP stems before
      building (make reuses the rest), speeding up per-file testing.
    - Returns (build_ok, build_output, benchmark_fail_details, bench_elapsed).
    If build_ok is True, build_output contains the benchmark output.
    bench_elapsed is 0.0 when build failed.
    """
    # ── Copy .cpp/.h for PASS+WIP, remove for others ──
    for sub in ('mis', 'mds', 'bd'):
        d = build_dir / sub
        d.mkdir(parents=True, exist_ok=True)
        for cpp in list(d.glob('*.cpp')):
            cpp.unlink(missing_ok=True)
        for h in list(d.glob('*.h')):
            h.unlink(missing_ok=True)

    from pathlib import Path as _P
    for s in pass_wip_stems:
        subdir, fname = s.split('/', 1)
        stem = _P(fname).stem
        for ext in ('.cpp', '.h'):
            src = (cpp_candidates / subdir / fname).with_suffix(ext)
            if not src.exists():
                src = cpp_candidates / subdir / f'{stem}{ext}'
            # Also check flat cpp_candidates
            alt = cpp_candidates / f'{stem}{ext}'
            if alt.exists():
                src = alt
            if src.exists():
                shutil.copy2(str(src), str(build_dir / subdir / f'{stem}{ext}'))

    # ── Incremental: remove only the .o files for WIP stems ──
    if incremental:
        for s in pass_wip_stems:
            subdir, fname = s.split('/', 1)
            stem = _P(fname).stem
            o = build_dir / subdir / f'{stem}.o'
            o.unlink(missing_ok=True)

    regenerate_makefiles(build_dir, pass_wip_stems, fflags, cxxflags)

    # ── Build ──
    log_dir = build_dir / 'f2c_log'
    log_dir.mkdir(parents=True, exist_ok=True)

    ok, build_output = build_all(build_dir, jobs, fflags, cxxflags, incremental=incremental)
    if not ok:
        return False, build_output, '', 0.0

    # ── Benchmark ──
    bench_start = time.monotonic()
    passed, bench_output, fail_details = run_benchmark(build_dir)
    bench_elapsed = time.monotonic() - bench_start
    build_output += '\n' + bench_output
    if not passed:
        return True, build_output, fail_details, bench_elapsed

    return True, build_output, '', bench_elapsed


def _copilot_modified_deepf2c(project_root: Path, prev_files: set[str]) -> bool:
    """Check whether copilot modified any deepf2c source files (.py in src/)."""
    src_dir = project_root / 'src'
    for py in src_dir.rglob('*.py'):
        try:
            if str(py) not in prev_files:
                return True
        except Exception:
            pass
    return False


def _snapshot_py_files(project_root: Path) -> set[str]:
    """Return set of paths of all .py files under src/ for comparison."""
    src_dir = project_root / 'src'
    return {str(p) for p in src_dir.rglob('*.py') if p.is_file()}


def incremental_test(success_src_subdir: list[tuple[Path, str]], build_dir: Path,
                     cpp_candidates: Path, jobs: int,
                     keep_going: bool = False,
                     copilot: bool = False,
                     no_fallback: bool = False,
                     resume: bool = False,
                     incremental: bool = False,
                     retry: bool = False,
                     fflags: str = '', cxxflags: str = '') \
                     -> tuple[set[str], dict]:
    """State-machine incremental test.

    State per stem: TODO → WIP → PASS.

    1. All convertible stems start as TODO.
    2. Pick first TODO (or WIP), mark WIP if needed.
    3. Build with PASS+WIP as .cpp, TODO as .f, run benchmark.
    4. If PASS → mark PASS, save state, advance to next.
    5. If FAIL + copilot → invoke copilot → if deepf2c changed, reconvert
       ALL PASS+WIP stems, retry same WIP.
    6. If copilot gave up → leave as WIP, advance to next (keep_going) or stop.
    """
    from collections import OrderedDict

    # ── Initialize state ──
    # Keys are relative paths: "subdir/filename" (e.g. "mis/a42a8.f")
    # Preserve insertion order — user can reorder f2c_state.json to control the sequence.
    relpath_keys: list[str] = []
    for src, sub in success_src_subdir:
        relpath_keys.append(f"{sub}/{src.name}")

    # Load existing state only when --resume
    state_path = build_dir / STATE_FILE
    if resume and state_path.exists():
        saved = json.loads(state_path.read_text())
        stem_status: dict[str, str] = saved.get('stem_status', {})

        # --retry: reset WIP, BUILD_FAIL (and other non-PASS states) to TODO
        # so they will be retried.  PASS stays as-is.
        if retry:
            RETRY_RESET = ('WIP', 'BUILD_FAIL') #, 'TIMEOUT', 'SLOW', 'CRASHED', 'BENCHMARK_FAIL'
            for k in list(stem_status.keys()):
                if stem_status[k] in RETRY_RESET:
                    stem_status[k] = 'TODO'
    else:
        stem_status = {}

    # New stems that haven't been triaged yet → TODO
    # (when not --resume, this means ALL stems start as TODO)
    for rk in relpath_keys:
        if rk not in stem_status:
            stem_status[rk] = 'TODO'

    def _save():
        state = {
            'stem_status': stem_status,
            'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
        state_path.write_text(json.dumps(state, indent=2))

    log_dir = build_dir / 'f2c_log'
    log_dir.mkdir(parents=True, exist_ok=True)

    MAX_COPILOT_ATTEMPTS = 20

    # ── Main retry loop ──
    # Each iteration picks the first TODO (→WIP) or WIP, builds+benchmarks.
    # PASS → marks PASS; no copilot FAIL → marks FAIL; copilot FAIL → calls
    # copilot, stem stays WIP, loop naturally picks it again.
    copilot_attempts: dict[str, int] = {}
    while True:
        # Find first TODO or WIP.
        # Iterate in dict insertion order (preserved from f2c_state.json)
        # so the user can control the sequence by editing the JSON.
        next_key = ''
        for s in stem_status:
            st = stem_status[s]
            if st in ('TODO', 'WIP'):
                next_key = s
                break
        if not next_key:
            print(f"  All tasks complete — {len([v for v in stem_status.values() if v=='PASS'])} PASS")
            break

        subdir, fname = next_key.split('/', 1)
        next_stem = Path(fname).stem

        # Mark WIP if TODO
        if stem_status[next_key] == 'TODO':
            stem_status[next_key] = 'WIP'
            copilot_attempts[next_key] = 0
            _save()
            print("--------------------------------------------")
            print(f"  {_C['cyan']}[WIP]{_C['reset']} {next_key}")

        # Compute PASS+WIP set (keys are relative paths with full filenames)
        pass_wip = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}

        # Show current pass/fail totals (for status line later)
        n_pass = sum(1 for st in stem_status.values() if st == 'PASS')
        n_wip = sum(1 for st in stem_status.values() if st == 'WIP')

        # ── Build + benchmark ──
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        print(f"  building ({len(pass_wip)} cpp, {len(stem_status) - len(pass_wip)} f files) ...", end=' ', flush=True)
        build_start = time.monotonic()
        build_ok, build_output, fail_details, _bench_elapsed = _build_and_benchmark(
            pass_wip, cpp_candidates, build_dir, fflags, cxxflags, jobs,
            incremental=incremental)
        build_elapsed = time.monotonic() - build_start

        sub_log_dir = log_dir / subdir
        sub_log_dir.mkdir(parents=True, exist_ok=True)
        build_log = sub_log_dir / f'{next_stem}.log'
        build_log.write_text(build_output)

        # Compute failure breakdown for status line
        n_build_fail = sum(1 for v in stem_status.values() if v == 'BUILD_FAIL')
        FAIL_TYPES = ('BUILD_FAIL', 'TIMEOUT', 'SLOW', 'CRASHED', 'BENCHMARK_FAIL')
        n_fail = sum(1 for v in stem_status.values() if v in FAIL_TYPES)
        n_bench_fail = n_fail - n_build_fail
        c = _C
        total = n_pass + n_build_fail + n_bench_fail + 1  # +1 for current stem

        if not build_ok:
            n_bfail_next = n_build_fail + 1
            print(f"{c['red']}FAIL time: {build_elapsed:.1f}s{c['reset']}")
            pc_pass  = n_pass * 100.0 / total
            pc_bfail = n_bfail_next * 100.0 / total
            pc_benf  = n_bench_fail * 100.0 / total
            print(f"  [{c['green']}{n_pass}({pc_pass:.1f}%){c['reset']} | "
                  f"{c['red']}{n_bfail_next}({pc_bfail:.1f}%){c['reset']} | "
                  f"{c['yellow']}{n_bench_fail}({pc_benf:.1f}%){c['reset']}]"
                  f" {next_key}", flush=True)
        elif fail_details:
            n_benf_next = n_bench_fail + 1
            # Benchmark failed – parse breakdown from benchmark output
            print(f"{c['green']}PASS time: {build_elapsed:.1f}s{c['reset']}")
            bc = _parse_benchmark_counts(build_output)
            if bc['crash'] > 0:
                print(f"  benchmark {c['red']}CRASH({bc['crash']}){c['reset']} time: {_bench_elapsed:.1f}s")
            elif bc['diff'] > 0:
                print(f"  benchmark {c['yellow']}DIFF({bc['diff']}){c['reset']} time: {_bench_elapsed:.1f}s")
            elif bc['timeout'] > 0:
                print(f"  benchmark {c['cyan']}TIMEOUT({bc['timeout']}){c['reset']} time: {_bench_elapsed:.1f}s")
            else:
                print(f"  benchmark {c['green']}PASS({bc['p']}){c['reset']} time: {_bench_elapsed:.1f}s")
            pc_pass  = n_pass * 100.0 / total
            pc_bfail = n_build_fail * 100.0 / total
            pc_benf  = n_benf_next * 100.0 / total
            print(f"  [{c['green']}{n_pass}({pc_pass:.1f}%){c['reset']} | "
                  f"{c['red']}{n_build_fail}({pc_bfail:.1f}%){c['reset']} | "
                  f"{c['yellow']}{n_benf_next}({pc_benf:.1f}%){c['reset']}]"
                  f" {next_key}", flush=True)
        else:
            print(f"{c['green']}PASS time: {build_elapsed:.1f}s{c['reset']}")
            # Benchmark succeeded – also print breakdown
            bc = _parse_benchmark_counts(build_output)
            if bc['total'] > 0:
                if bc['crash'] > 0:
                    print(f"  benchmark {c['red']}CRASH({bc['crash']}){c['reset']} time: {_bench_elapsed:.1f}s")
                elif bc['diff'] > 0:
                    print(f"  benchmark {c['yellow']}DIFF({bc['diff']}){c['reset']} time: {_bench_elapsed:.1f}s")
                elif bc['timeout'] > 0:
                    print(f"  benchmark {c['cyan']}TIMEOUT({bc['timeout']}){c['reset']} time: {_bench_elapsed:.1f}s")
                else:
                    print(f"  benchmark {c['green']}PASS({bc['p']}){c['reset']} time: {_bench_elapsed:.1f}s")
            n_pass_next = n_pass + 1
            pc_pass  = n_pass_next * 100.0 / total
            pc_bfail = n_build_fail * 100.0 / total
            pc_benf  = n_bench_fail * 100.0 / total
            print(f"  [{c['green']}{n_pass_next}({pc_pass:.1f}%){c['reset']} | "
                  f"{c['red']}{n_build_fail}({pc_bfail:.1f}%){c['reset']} | "
                  f"{c['yellow']}{n_bench_fail}({pc_benf:.1f}%){c['reset']}]"
                  f" {next_key}", flush=True)
            stem_status[next_key] = 'PASS'
            _save()
            # Compute binary hash
            nastran_exe = build_dir / 'bin' / 'nastran'
            _build_hash = _file_sha256(nastran_exe) if nastran_exe.exists() else ''
            _append_result(build_dir, {
                'stem': next_stem, 'subdir': subdir,
                'passed': True, 'status': 'PASS',
                'reason': '', 'build_time': now,
                'build_hash': _build_hash,
                'benchmark_time': f"{_bench_elapsed:.1f}s",
                'cxx_count': len(pass_wip),
                'fail_details': '',
            })
            continue  # loop picks next TODO/WIP

        # Determine failure type
        if not build_ok:
            _fail_type = 'BUILD_FAIL'
        elif fail_details:
            _first = fail_details.split(';')[0].strip()
            if _first.startswith('TIMEOUT'):
                _fail_type = 'TIMEOUT'
            elif _first.startswith('SLOW'):
                _fail_type = 'SLOW'
            elif _first.startswith('CRASHED'):
                _fail_type = 'CRASHED'
            else:
                _fail_type = 'BENCHMARK_FAIL'
        else:
            _fail_type = 'BENCHMARK_FAIL'

        # ── FAIL (build or benchmark) ──
        if not copilot:
            if no_fallback:
                print(f"    {_C['red']}FAIL{_C['reset']} — stopping (--no-fallback)")
                stem_status[next_key] = _fail_type
                _save()
                _append_result(build_dir, {
                    'stem': next_stem, 'subdir': subdir,
                    'passed': False, 'status': _fail_type,
                    'reason': fail_details or _fail_type,
                    'build_time': now, 'build_hash': '',
                    'benchmark_time': f"{_bench_elapsed:.1f}s" if fail_details else '',
                    'cxx_count': len(pass_wip),
                    'fail_details': fail_details,
                })
                pass_set = {s for s, st in stem_status.items() if st == 'PASS'}
                return pass_set, stem_status
            stem_status[next_key] = _fail_type
            _clean_cpp_h(build_dir)
            _save()
            _append_result(build_dir, {
                'stem': next_stem, 'subdir': subdir,
                'passed': False, 'status': _fail_type,
                'reason': fail_details or _fail_type,
                'build_time': now, 'build_hash': '',
                'benchmark_time': f"{_bench_elapsed:.1f}s" if fail_details else '',
                'cxx_count': len(pass_wip),
                'fail_details': fail_details,
            })
            if not keep_going:
                pass_set = {s for s, st in stem_status.items() if st == 'PASS'}
                return pass_set, stem_status
            continue  # stem is FAIL, loop picks next TODO/WIP

        # ── Copilot mode ──
        n_attempts = copilot_attempts.get(next_key, 0)
        if n_attempts >= MAX_COPILOT_ATTEMPTS:
            print(f"    copilot exhausted {MAX_COPILOT_ATTEMPTS} attempts — giving up")
            stem_status[next_key] = _fail_type
            _save()
            if not keep_going:
                pass_set = {s for s, st in stem_status.items() if st == 'PASS'}
                return pass_set, stem_status
            continue  # loop picks next TODO/WIP (this one stays WIP but skipped by max attempts)

        copilot_attempts[next_key] = n_attempts + 1
        status_msg = fail_details.split(';')[0].strip() if fail_details else 'BUILD_FAIL'
        py_before = _snapshot_py_files(PROJECT_ROOT)
        rc = _run_copilot(next_stem, subdir, status_msg, build_dir)
        if rc != 0:
            print(f"    copilot gave up — {next_key} stays WIP")
            stem_status[next_key] = _fail_type
            _save()
            if not keep_going:
                pass_set = {s for s, st in stem_status.items() if st == 'PASS'}
                return pass_set, stem_status
            continue  # stem stays WIP, loop will pick it again unless keep_going stopped us

        # copilot returned 0 — check if deepf2c .py changed
        py_after = _snapshot_py_files(PROJECT_ROOT)
        if py_after != py_before:
            # Wipe cpp_candidates so the next pipeline run starts fresh;
            # stale .cpp/.h from previous deepf2c could cause subtle bugs.
            import shutil
            if cpp_candidates.exists():
                shutil.rmtree(cpp_candidates)
            # Re-convert all PASS+WIP, regenerate Makefiles
            pass_wip2 = {s for s, st in stem_status.items() if st in ('PASS', 'WIP')}
            print(f"    deepf2c changed — re-converting ALL {len(pass_wip2)} PASS+WIP files ...")
            _reconvert_all(pass_wip2, cpp_candidates, build_dir)
            regenerate_makefiles(build_dir, pass_wip2, fflags, cxxflags)
        # loop picks this WIP again (still first in sorted order)

    pass_set = {s for s, st in stem_status.items() if st == 'PASS'}
    return pass_set, stem_status


# ═══════════════════════════════════════════════════════════════
# State persistence (for --resume)
# ═══════════════════════════════════════════════════════════════

STATE_FILE = 'f2c_state.json'


def _file_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file, returning hex digest."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


BUILD_TAG_FILENAME = ".build_tag"


def _update_build_tag(build_dir: Path, clean_first: bool):
    """Write a build-tag file recording the binary hash and build time.

    The tag file contains:
      BINARY_HASH=<sha256 of the nastran executable>
      BUILD_TIME=<timestamp>

    On subsequent builds, compares the current binary hash against the
    recorded hash. Only updates the timestamp when the binary changed
    (i.e., a rebuild produced a different executable).
    """
    tag_file = build_dir / BUILD_TAG_FILENAME
    nastran_exe = build_dir / 'bin' / 'nastran'

    if not nastran_exe.exists():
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
    print(f"[BUILD] Build tag updated: {timestamp} (hash={current_hash[:12]}...)")
    return True


# ═══════════════════════════════════════════════════════════════
# Logging
# ═══════════════════════════════════════════════════════════════

def _init_summary(build_dir: Path, resume: bool = False) -> None:
    """Write summary.txt header (skips if resuming and file exists)."""
    summary_path = build_dir / 'summary.txt'
    if resume and summary_path.exists():
        return
    summary_path.write_text(
        "# NASTRAN C++ Conversion — Target Summary\n"
        f"# Started: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        "# ───────────────────────────────────────────────\n")


def _append_result(build_dir: Path, info: dict) -> None:
    """Append one target block to summary.txt."""
    stem = info.get('stem', '?')
    subdir = info.get('subdir', '?')
    label = f"{subdir}/{stem}"
    status = info.get('status', '?')
    build_time = info.get('build_time', '')
    build_hash = info.get('build_hash', '') or '-'
    bench_time = info.get('benchmark_time', '')
    cxx_count = info.get('cxx_count', 0)
    build_log = info.get('build_log_path', '')
    test_log = info.get('test_log_path', '')
    reason = info.get('reason', '') or info.get('fail_details', '')

    lines = [f"# ── {label} ──"]
    lines.append(f"  Status:         {status}")
    if build_time:
        lines.append(f"  Build time:     {build_time}")
    if build_hash and build_hash != '-':
        lines.append(f"  Build hash:     {build_hash[:16]}")
    if cxx_count:
        lines.append(f"  C++ files:      {cxx_count}")
    if bench_time:
        lines.append(f"  Benchmark:      {bench_time}")
    # Show log path for non-PASS targets (as the "Reason" field)
    if status != 'PASS':
        if build_log:
            rel = os.path.relpath(build_log, build_dir)
            lines.append(f"  Reason:         {rel}")
        elif test_log:
            rel = os.path.relpath(test_log, build_dir)
            lines.append(f"  Reason:         {rel}")
        elif reason:
            lines.append(f"  Reason:         {reason}")
    elif reason:
        lines.append(f"  Reason:         {reason}")
    lines.append("")

    with (build_dir / 'summary.txt').open('a') as f:
        f.write('\n'.join(lines) + '\n')


def _append_summary_totals(build_dir: Path, n_pass: int, n_fail: int) -> None:
    """Append totals line to summary.txt."""
    total = n_pass + n_fail
    with (build_dir / 'summary.txt').open('a') as f:
        f.write(f"# ───────────────────────────────────────────────\n"
                f"  PASS: {n_pass}  FAIL: {n_fail}  TOTAL: {total}\n")


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def build(build_dir: Path, jobs: int, clean: bool = False,
          dry_run: bool = False, resume: bool = False,
          f2c: bool = False, keep_going: bool = False,
          copilot: bool = False, no_fallback: bool = False,
          targets: 'list[str]' = None,
          fallback_after_test: bool = False,
          incremental: bool = False,
          retry: bool = False,
          mode: str = 'debug') -> None:
    """Orchestrate the full pipeline."""
    build_dir = build_dir.resolve()
    cpp_candidates = build_dir / 'cpp_candidates'
    log_dir = build_dir / 'f2c_log'
    fflags, cxxflags = _get_flags(mode)

    # ── Clean (after reading state, so --clean --resume works) ──
    if clean and build_dir.exists():
        state_path = build_dir / STATE_FILE
        saved_state = state_path.read_text() if state_path.exists() else None
        print("[CLEAN] Removing build directory ...")
        shutil.rmtree(build_dir)
        if saved_state is not None:
            build_dir.mkdir(parents=True, exist_ok=True)
            state_path.write_text(saved_state)

    build_dir.mkdir(parents=True, exist_ok=True)

    # Start with a clean f2c_log directory unless resuming
    if not resume and log_dir.exists():
        shutil.rmtree(log_dir)

    # ── Phase 1: Scan ──
    print("=" * 60)
    print("  Phase 1: Scanning NASTRAN-95 source tree")
    print("=" * 60)
    sources = scan_sources()
    print(f"  Found {len(sources)} .f files "
          f"(mis={sum(1 for s in sources if s.parent.name=='mis')}, "
          f"mds={sum(1 for s in sources if s.parent.name=='mds')}, "
          f"bd={sum(1 for s in sources if s.parent.name=='bd')})")
    if dry_run:
        return

    # Build stem→subdir map once
    stem_to_subdir: dict[str, str] = {}
    for src in sources:
        stem_to_subdir[src.stem] = src.parent.name

    # ── Phase 2: Convert ──
    print()
    print("=" * 60)
    print("  Phase 2: Converting .f → .cpp (deepf2c pipeline)")
    print("=" * 60)

    # Auto-enable f2c when clean or cpp_candidates missing/empty
    has_cpp = bool(cpp_candidates.exists() and list(cpp_candidates.rglob("*.cpp")))
    f2c_auto = clean or not has_cpp
    pipeline_log = None
    if f2c or f2c_auto:
        if f2c_auto and not f2c:
            print("[CONVERT] Auto-enabled (--clean or missing cpp_candidates/)")
        # --f2c: clean cpp_candidates first so pipeline runs fresh
        if f2c and cpp_candidates.exists():
            print("[CONVERT] --f2c: removing old cpp_candidates/ ...")
            shutil.rmtree(cpp_candidates)
        done_sentinel = cpp_candidates / '_pipeline_done'
        if not done_sentinel.exists() or clean:
            pipeline_log = run_pipeline(sources, cpp_candidates, jobs)
            organize_pipeline_output(cpp_candidates, stem_to_subdir)
            done_sentinel.touch()
        else:
            print("[CONVERT] Pipeline already done — skipping (use --clean to re-run)")
    else:
        print("[CONVERT] Skipped (use --f2c to re-run). Using existing cpp_candidates/ ...")

    # Parse pipeline failures from log (more reliable than .cpp existence check)
    pipeline_failed: set[str] = set()
    if pipeline_log and pipeline_log.exists():
        pipeline_failed = _parse_pipeline_failures(pipeline_log)
    elif (build_dir / 'pipeline.log').exists():
        pipeline_failed = _parse_pipeline_failures(build_dir / 'pipeline.log')

    if pipeline_failed:
        print(f"  Pipeline [FAIL]: {len(pipeline_failed)} files")
        log_dir = build_dir / 'f2c_log'
        log_dir.mkdir(parents=True, exist_ok=True)
        failed_log = log_dir / 'pipeline_failed.txt'
        with failed_log.open('w') as f:
            f.write(f"# Pipeline-failed files (excluded from C++ build/benchmark)\n")
            f.write(f"# Total: {len(pipeline_failed)}\n")
            for stem in sorted(pipeline_failed):
                f.write(f"#   {stem}\n")
        print(f"  Failed list: {failed_log}")

    # --f2c: only run pipeline, then exit
    if f2c:
        print("[CONVERT] --f2c specified, exiting after pipeline.")
        return

    # Categorize: look in cpp_candidates/{mis,mds,bd}/ + cross-check pipeline log
    success_src_subdir: list[tuple[Path, str]] = []
    fallback_srcs: list[Path] = []
    for src in sources:
        sub = stem_to_subdir[src.stem]
        # Exclude if pipeline logged [FAIL] (even if a .cpp stub exists)
        if src.stem in pipeline_failed:
            fallback_srcs.append(src)
            continue
        cpp = cpp_candidates / sub / (src.stem + '.cpp')
        if cpp.exists():
            success_src_subdir.append((src, sub))
        else:
            fallback_srcs.append(src)
    print(f"  Converted: {len(success_src_subdir)} / {len(sources)} files have .cpp")
    if pipeline_failed:
        print(f"    (excluded {len(pipeline_failed)} pipeline [FAIL] files with stub .cpp)")
    print(f"  Fallback:  {len(fallback_srcs)} files (pipeline failed — excluded from build/benchmark)")

    # Write f2c failure log for diagnostics
    if fallback_srcs:
        log_dir = build_dir / 'f2c_log'
        log_dir.mkdir(parents=True, exist_ok=True)
        failed_log = log_dir / 'fallback_files.txt'
        lines = ["# Pipeline-failed files (excluded from C++ build/benchmark)\n"]
        lines.append("# These files do NOT have valid .cpp output.\n")
        lines.append(f"# Total: {len(fallback_srcs)}\n")
        for src in sorted(fallback_srcs, key=lambda s: s.name):
            marker = " [FAIL]" if src.stem in pipeline_failed else ""
            lines.append(f"#   {src.parent.name}/{src.name}{marker}\n")
        failed_log.write_text(''.join(lines))
        print(f"  Failed list: {failed_log}")

        # Also append to summary
        with (build_dir / 'summary.txt').open('a') as f:
            f.write(f"# Pipeline failed: {len(fallback_srcs)} files\n")
            for src in sorted(fallback_srcs, key=lambda s: s.name):
                marker = " [FAIL]" if src.stem in pipeline_failed else ""
                f.write(f"#   SKIP {src.parent.name}/{src.name}{marker}\n")
            f.write("\n")

    # ── Target filter ──
    if targets:
        parsed: 'list' = []
        for t in targets:
            if '/' in t:
                sub, stem = t.split('/', 1)
                parsed.append((sub, stem))
            else:
                parsed.append((None, t))
        filtered: list[tuple[Path, str]] = []
        for src, sub in success_src_subdir:
            for p_sub, p_stem in parsed:
                if src.stem == p_stem and (p_sub is None or sub == p_sub):
                    filtered.append((src, sub))
                    break
        matched_stems = {s.stem for s, _ in filtered}
        for p_sub, p_stem in parsed:
            if p_stem not in matched_stems:
                label = f"{p_sub}/{p_stem}" if p_sub else p_stem
                print(f"  {_C['yellow']}[SKIP]{_C['reset']} {label} — no .cpp (pipeline failed), excluded from build")
        if not filtered:
            print(f"[TARGET] No convertible targets matched {targets}")
            print(f"  Available convertible stems (sample): {sorted(s.stem for s, _ in success_src_subdir[:5])}...")
            return
        print(f"  Target filter: {len(filtered)} of {len(success_src_subdir)} files selected")
        success_src_subdir = filtered

    # ── Phase 3: Setup build directory ──
    print()
    print("=" * 60)
    print("  Phase 3: Setting up build directory + incremental test")
    print("=" * 60)
    setup_build_dir(build_dir)

    # ── Incremental test ──
    _init_summary(build_dir, resume)
    if success_src_subdir:
        print()
        print(f"  Testing {len(success_src_subdir)} files incrementally ...")
        print(f"  State machine: TODO → WIP → PASS (PASS+WIP use .cpp, TODO uses .f)")
        print(f"  (build + benchmark; failures logged to {log_dir}/)")
        print()

        final_pass_set, _final_stem_status = incremental_test(
            success_src_subdir, build_dir, cpp_candidates, jobs,
            keep_going=keep_going,
            copilot=copilot,
            no_fallback=no_fallback,
            resume=resume,
            incremental=incremental,
            retry=retry,
            fflags=fflags, cxxflags=cxxflags)
    else:
        final_pass_set = set()
        _final_stem_status = {}

    # ── Save final state ──
    (build_dir / 'converted.txt').write_text(
        '\n'.join(sorted(final_pass_set)) + '\n')

    # ── Append totals to summary ──
    n_pass = len(final_pass_set)
    FAIL_TYPES = ('BUILD_FAIL', 'TIMEOUT', 'SLOW', 'CRASHED', 'BENCHMARK_FAIL')
    n_fail = sum(1 for v in _final_stem_status.values() if v in FAIL_TYPES)
    _append_summary_totals(build_dir, n_pass, n_fail)

    # ── Build tag (hash of nastran binary) ──
    _update_build_tag(build_dir, clean)

    # ── Summary ──
    print()
    print("=" * 60)
    print("  BUILD COMPLETE")
    print("=" * 60)
    print(f"  Total .f sources:     {len(sources)}")
    print(f"  Pipeline converted:   {len(success_src_subdir)} .cpp generated")
    print(f"  Pipeline fallback:    {len(fallback_srcs)} parse errors")
    print(f"  C++ in final build:   {len(final_pass_set)} files")
    print(f"  Reverted to Fortran:  {n_fail} files")
    if _final_stem_status:
        sv = _final_stem_status.values()
        n_build = sum(1 for v in sv if v == 'BUILD_FAIL')
        n_time  = sum(1 for v in sv if v == 'TIMEOUT')
        n_slow  = sum(1 for v in sv if v == 'SLOW')
        n_crash = sum(1 for v in sv if v == 'CRASHED')
        n_bench = sum(1 for v in sv if v == 'BENCHMARK_FAIL')
        _c = _C
        print(f"    ├─ {_c['red']}BUILD_FAIL:{_c['reset']}      {n_build}")
        print(f"    ├─ TIMEOUT (>60s):  {n_time}")
        print(f"    ├─ SLOW (>30s):     {n_slow}")
        print(f"    ├─ CRASHED:         {n_crash}")
        print(f"    └─ {_c['yellow']}BENCHMARK_FAIL:{_c['reset']}  {n_bench}")
    print(f"  Executables:          {build_dir / 'bin'}/")
    print(f"  Failure logs:         {log_dir}/")
    print()


def main() -> None:
    parser = argparse.ArgumentParser(
        description='NASTRAN-95 Incremental C++ Conversion & Build')
    parser.add_argument('--build-dir', '-b',
                        default=str(DEFAULT_BUILD_DIR),
                        help=f'Build directory (default: {DEFAULT_BUILD_DIR})')
    parser.add_argument('--jobs', '-j', type=int, default=cpu_count(),
                        help=f'Parallel jobs (default: {cpu_count()})')
    parser.add_argument('--clean', '-c', action='store_true',
                        help='Clean build directory and restart')
    parser.add_argument('--resume', '-r', action='store_true',
                        help='Resume from last saved state')
    parser.add_argument('-k', '--keep-going', action='store_true',
                        help='Continue testing remaining files after a failure'
                             ' (default: stop at first failure)')
    parser.add_argument('--copilot', action='store_true',
                        help='On build/benchmark failure, invoke copilot '
                             '(nastran-debug skill) to analyze and fix. '
                             'Retries until success or copilot gives up.')
    parser.add_argument('--no-fallback', action='store_true',
                        help='On failure, keep .cpp/.h and stop immediately '
                             '(do NOT fall back to Fortran). Conflicts with -k/--keep-going.')
    parser.add_argument('--dry-run', '-n', action='store_true',
                        help='Show what would happen without doing it')
    parser.add_argument('--f2c', action='store_true',
                        help='Run deepf2c pipeline to regenerate .cpp/.h '
                             '(default: skip, use existing cpp_candidates/)')
    parser.add_argument('--target', '-t', action='append', default=[],
                        help='Specific stem (e.g. "adr") or subdir/stem (e.g. "mis/adr") '
                             'to test.  May be repeated.  Skips all non-target files.')
    parser.add_argument('--fallback-after-test', action='store_true',
                        help='Even if build+benchmark pass, revert the file to Fortran '
                             '(useful for testing conversion without committing to it).')
    parser.add_argument('--mode', '-m', choices=['debug', 'release'],
                        default='debug',
                        help='Build mode: debug (-O0 -g) or release (-O2)'
                             ' (default: debug)')
    parser.add_argument('--incremental', '-i', action='store_true',
                        help='Incremental build: during per-file testing, only '
                             'recompile the WIP .cpp (delete its .o, rebuild, '
                             'relink).  Other .o files are preserved so make '
                             'can skip them.  Much faster for large test sets '
                             'but may mask ABI conflicts between .cpp objects.')
    parser.add_argument('--retry', action='store_true',
                        help='Like --resume, but also resets WIP, BUILD_FAIL, '
                             'and other non-PASS states back to TODO so they '
                             'will be retried.  Implies --resume.')
    args = parser.parse_args()

    if args.no_fallback and args.keep_going:
        parser.error("--no-fallback conflicts with -k/--keep-going")
    if args.retry:
        args.resume = True

    build(Path(args.build_dir), args.jobs,
          clean=args.clean, dry_run=args.dry_run, resume=args.resume,
          f2c=args.f2c, keep_going=args.keep_going,
          copilot=args.copilot, no_fallback=args.no_fallback,
          targets=args.target or None,
          fallback_after_test=args.fallback_after_test,
          incremental=args.incremental,
          retry=args.retry,
          mode=args.mode)


if __name__ == '__main__':
    main()
