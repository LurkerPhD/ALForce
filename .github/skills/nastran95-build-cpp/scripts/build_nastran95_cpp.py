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
    
    Used to organize pipeline output into f2c_temp/{mis,mds,bd}/.
    """
    m: dict[str, str] = {}
    for src in sources:
        m[src.stem] = src.parent.name
    return m


def organize_pipeline_output(f2c_temp: Path, source_map: dict[str, str]) -> None:
    """Move flat pipeline output into f2c_temp/{mis,mds,bd}/ subdirs."""
    for subname in ('mis', 'mds', 'bd'):
        (f2c_temp / subname).mkdir(parents=True, exist_ok=True)
    # Also copy common_blocks to root (shared)
    for f in list(f2c_temp.iterdir()):
        if f.suffix not in ('.cpp', '.h') or f.parent != f2c_temp:
            continue
        stem = f.stem
        if stem in source_map:
            sub = source_map[stem]
            dst = f2c_temp / sub / f.name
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
    one by one during incremental testing from f2c_temp/.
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
    f2c_temp = build_dir / 'f2c_temp'
    for shared_name in ('common_blocks.h', 'common_blocks.cpp'):
        src = f2c_temp / shared_name
        if src.exists():
            shutil.copy2(str(src), str(build_dir / shared_name))


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Makefile generation (mixed .f / .cpp)
# ═══════════════════════════════════════════════════════════════

def _gen_root_makefile(build_dir: Path, cxxflags: str) -> str:
    """Root Makefile: build libfcom.so from common_blocks.cpp."""
    bin_dir = build_dir / 'bin'
    return f"""# Root Makefile — COMMON block shared library
DELETE = rm -f
CXX = g++
CXXFLAGS += {cxxflags} -I$(RUNTIME_DIR) -fPIC
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_dir}
BIN_DIR = {bin_dir}

.SUFFIXES:
.PHONY: all clean

all: $(BIN_DIR)/libfcom.so

common_blocks.o: common_blocks.cpp
\t$(CXX) $(CXXFLAGS) -c -o $@ $<

$(BIN_DIR)/libfcom.so: common_blocks.o | $(BIN_DIR)
\t$(CXX) -shared -o $@ $<

$(BIN_DIR):
\t@mkdir -p $(BIN_DIR)

clean:
\t-$(DELETE) common_blocks.o
\t-$(DELETE) $(BIN_DIR)/libfcom.so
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
        f'{o}: {c}\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
        for c, o in zip(cpp_list, cpp_objs)
    ) if cpp_list else '# (no C++ sources)'

    return f"""# MIS Library Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(RUNTIME_DIR) -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp -lstdc++
AR = ar
MOD = cr
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mis.parent}

ALL_OBJS = {' '.join(all_objs)}

default: libnastran.a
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
        f'{s}.o: {s}.cpp\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
        for s in all_stems
        if s in converted and (build_bd / f'{s}.cpp').exists()
    ) if any(s in converted and (build_bd / f'{s}.cpp').exists()
            for s in all_stems) else '# (no C++ sources)'

    all_objs = []
    for s in all_stems:
        if s in converted and (build_bd / f'{s}.cpp').exists():
            all_objs.append(f'{s}.o')
        else:
            all_objs.append(f'{s}.o')

    return f"""# BD Objects Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(RUNTIME_DIR) -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_bd.parent}

ALL_OBJS = {' '.join(sorted(set(all_objs)))}

default: all
all: $(ALL_OBJS)

{rules_f}

{rules_cpp}

.PHONY: clean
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
        f'{s}.o: {s}.cpp\n\t$(CXX) $(CXXFLAGS) -c -o $@ $<'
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

    # If any C++ objects are linked in, add -lstdc++ for the final link
    has_cxx = bool(converted)
    ldflags = '-lstdc++' if has_cxx else ''
    fcomlib = '-L$(BUILD_DIR)/bin -lfcom -Wl,-rpath,$(BUILD_DIR)/bin'

    return f"""# MDS Executables Makefile — mixed Fortran / C++
DELETE = rm -f
FC = gfortran
CXX = g++
FFLAGS += {fflags}
CXXFLAGS += {cxxflags} -I$(RUNTIME_DIR) -I$(BUILD_DIR) -I$(BUILD_DIR)/f2c_temp
RUNTIME_DIR = {RUNTIME_DIR}
BUILD_DIR = {build_mds.parent}
NASTTRAN_OBJS = {' '.join(nastran_objs)}
BD_OBJS = {all_bd_objs}
LIBNASTRAN = {lib_path}
LDFLAGS = {ldflags}
FCOMLIB = {fcomlib}

default: nastran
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
    """Write Makefiles for root, mis/, bd/, mds/ with current converted set."""
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'

    (build_dir / 'Makefile').write_text(
        _gen_root_makefile(build_dir, cxxflags))
    (build_mis / 'Makefile').write_text(
        _gen_mis_makefile(build_mis, converted, fflags, cxxflags))
    (build_bd / 'Makefile').write_text(
        _gen_bd_makefile(build_bd, converted, fflags, cxxflags))
    (build_mds / 'Makefile').write_text(
        _gen_mds_makefile(build_mds, build_bd, build_mis, converted, fflags, cxxflags))


# ═══════════════════════════════════════════════════════════════
# Phase 3 — Build
# ═══════════════════════════════════════════════════════════════

def build_all(build_dir: Path, jobs: int, fflags: str = '', cxxflags: str = '') -> tuple[bool, str]:
    """Build root (libfcom.so) + MIS library + BD objects + MDS executables.

    Returns (success, full_build_output).  No output is printed to screen."""
    build_mis = build_dir / 'mis'
    build_bd  = build_dir / 'bd'
    build_mds = build_dir / 'mds'
    build_bin = build_dir / 'bin'

    # Always clean old objects so every build starts from scratch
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
            shutil.copy2(str(src), str(build_bin / exe))
    # Install libfcom.so so nastran can find it at runtime
    libfcom_src = build_dir / 'libfcom.so'
    if libfcom_src.exists():
        shutil.copy2(str(libfcom_src), str(build_bin / 'libfcom.so'))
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
    except subprocess.TimeoutExpired:
        return (False,
                '[BUILD_TIMEOUT] Benchmark suite exceeded 60s total\n',
                'TIMEOUT: benchmark suite total time exceeded 60s')
    passed = False
    failure_details = ''
    if 'RESULTS SUMMARY' in output:
        # Parse all failure lines (TIMEOUT, SLOW, CRASHED, FAIL) from results
        section = output.split('RESULTS SUMMARY')[1]
        # Collect all non-PASS lines
        fail_lines = []
        for line in section.splitlines():
            stripped = line.strip()
            if (stripped.startswith('TIMEOUT') or stripped.startswith('SLOW')
                    or stripped.startswith('CRASHED') or stripped.startswith('FAIL')):
                fail_lines.append(stripped)
        if fail_lines:
            failure_details = '; '.join(fail_lines)
        # Parse FAIL: count from RESULTS SUMMARY section
        for line in section.splitlines():
            if line.strip().startswith('FAIL:'):
                parts = line.strip().split()
                if len(parts) >= 2:
                    try:
                        fail_count = int(parts[1])
                        passed = (fail_count == 0)
                    except ValueError:
                        passed = False
                break
    else:
        passed = (proc.returncode == 0)
    return passed, output, failure_details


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


def _clean_objects(build_dir: Path) -> None:
    """Delete all .o files from root, mis/, bd/, mds/ to force clean rebuild."""
    for sub in ('', 'mis', 'bd', 'mds'):
        d = build_dir / sub
        for o in d.glob('*.o'):
            o.unlink(missing_ok=True)


def _per_file_test_stem(stem: str, subdir: str, build_dir: Path, f2c_temp: Path,
                        converted: set[str], jobs: int,
                        fflags: str, cxxflags: str,
                        copilot: bool = False) -> dict:
    """Test a single file as .cpp: copy from f2c_temp → build, compile, benchmark.

    When *copilot* is True, any build or benchmark failure triggers copilot
    (nastran-debug skill) to attempt an automatic fix.  After copilot returns,
    the build + benchmark cycle is retried.  This repeats until success or
    copilot exits with non-zero (gave up).

    Returns a dict:
      passed, status, reason, build_log_path, test_log_path,
      build_time, build_hash, benchmark_time, fail_details
    On failure (and copilot=False) the .cpp/.h are removed so the .f symlink is used.
    """
    src_cpp = f2c_temp / subdir / f'{stem}.cpp'
    src_h   = f2c_temp / subdir / f'{stem}.h'
    dst_cpp = build_dir / subdir / f'{stem}.cpp'
    dst_h   = build_dir / subdir / f'{stem}.h'
    shutil.copy2(str(src_cpp), str(dst_cpp))
    if src_h.exists():
        shutil.copy2(str(src_h), str(dst_h))

    test_set = converted | {stem}
    regenerate_makefiles(build_dir, test_set, fflags, cxxflags)

    log_dir = build_dir / 'f2c_log'
    log_dir.mkdir(parents=True, exist_ok=True)
    build_log = log_dir / f'{stem}.log'
    test_log  = log_dir / f'{stem}_test.log'

    # ── Retry loop (only for copilot mode) ──
    max_attempts = 20 if copilot else 1
    for attempt in range(1, max_attempts + 1):
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        nastran_exe = build_dir / 'bin' / 'nastran'

        print(f"    building with {stem}.cpp (attempt {attempt}) ...", end=' ', flush=True)

        # ── Build ──
        ok, build_output = build_all(build_dir, jobs, fflags, cxxflags)
        build_log.write_text(build_output)

        if not ok:
            print(f"{_C['red']}BUILD FAILED{_C['reset']}")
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
                # copilot may have modified the .cpp; re-enter loop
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
        print(f"{_C['green']}BUILD OK{_C['reset']}")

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


def incremental_test(success_src_subdir: list[tuple[Path, str]], build_dir: Path,
                     converted: set[str], f2c_temp: Path, jobs: int,
                     keep_going: bool = False, resume_from: str = '',
                     fallback_after_test: bool = False,
                     copilot: bool = False,
                     fflags: str = '', cxxflags: str = '') \
                     -> tuple[set[str], list[dict]]:
    """Test each successfully-converted file one at a time.

    - Copy .cpp from f2c_temp/ → build/ subdir
    - Build with .cpp → benchmark
    - Keep .cpp if both pass; delete .cpp (revert to .f) if either fails
    - If keep_going=False (default): stop on first failure
    - If keep_going=True: log failure and continue to next file
    - If copilot=True: invoke nastran-debug skill on failure, retry
    - Returns (final_converted_set, failure_log_entries).
    """
    failures: list[dict] = []
    successes: list[dict] = []
    started = (resume_from == '')

    for i, (src, subdir) in enumerate(success_src_subdir):
        stem = src.stem
        if stem in converted:
            continue  # already done

        # Resume support
        if not started:
            if stem == resume_from:
                started = True
            else:
                continue

        _total = len(success_src_subdir)
        # Show running totals
        _n_success = len(successes)
        _n_build = sum(1 for f in failures if f.get('result') == 'BUILD_FAIL')
        _n_time = sum(1 for f in failures if f.get('result') == 'TIMEOUT')
        _n_slow = sum(1 for f in failures if f.get('result') == 'SLOW')
        _n_crash = sum(1 for f in failures if f.get('result') == 'CRASHED')
        _n_bench = sum(1 for f in failures if f.get('result') == 'BENCHMARK_FAIL')
        _n_bench += _n_time + _n_slow + _n_crash
        _proc = _n_success + _n_build + _n_bench
        _p = lambda x: f"{x / _proc * 100:.0f}%" if _proc else "0%"
        _c = _C
        print(f"  [{_c['green']}{_n_success}({_p(_n_success)}){_c['reset']}/"
              f"{_c['red']}{_n_build}({_p(_n_build)}){_c['reset']}/"
              f"{_c['yellow']}{_n_bench}({_p(_n_bench)}){_c['reset']}/"
              f"{_proc}] {subdir}/{stem}  ", flush=True)
        info = _per_file_test_stem(
            stem, subdir, build_dir, f2c_temp, converted, jobs,
            fflags, cxxflags, copilot=copilot)
        ts = time.strftime('%Y-%m-%d %H:%M:%S')
        if info['passed']:
            if not fallback_after_test:
                converted.add(stem)
            successes.append({'stem': stem, 'subdir': subdir, 'result': 'PASS', 'timestamp': ts})
        else:
            failures.append({
                'stem': stem, 'subdir': subdir,
                'source': str(src), 'reason': info['reason'],
                'result': info['status'], 'timestamp': ts,
            })
            _save_state(build_dir, converted, failures)
            if not keep_going:
                break
        _append_result(build_dir, info)

    return converted, failures, successes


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


def _save_state(build_dir: Path, converted: set[str],
                failures: list[dict]) -> None:
    """Write current progress to state file."""
    state = {
        'converted': sorted(converted),
        'failures': failures,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    (build_dir / STATE_FILE).write_text(json.dumps(state, indent=2))


def _load_state(build_dir: Path) -> tuple[set[str], list[dict]]:
    """Load progress from state file. Returns (converted_set, failures_list)."""
    sf = build_dir / STATE_FILE
    if not sf.exists():
        return set(), []
    state = json.loads(sf.read_text())
    return set(state.get('converted', [])), state.get('failures', [])


# ═══════════════════════════════════════════════════════════════
# Logging
# ═══════════════════════════════════════════════════════════════

def _init_summary(build_dir: Path) -> None:
    """Write summary.txt header (overwrites any previous file)."""
    (build_dir / 'summary.txt').write_text(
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
    build_log = info.get('build_log_path', '')
    test_log = info.get('test_log_path', '')
    reason = info.get('reason', '') or info.get('fail_details', '')

    lines = [f"# ── {label} ──"]
    lines.append(f"  Status:         {status}")
    if build_time:
        lines.append(f"  Build time:     {build_time}")
    if build_hash and build_hash != '-':
        lines.append(f"  Build hash:     {build_hash[:16]}")
    if bench_time:
        lines.append(f"  Benchmark:      {bench_time}")
    if status == 'BUILD_FAIL' and build_log:
        lines.append(f"  Build log:      {build_log}")
    if status != 'PASS' and status != 'BUILD_FAIL' and test_log:
        lines.append(f"  Test log:       {test_log}")
    if reason:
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
          copilot: bool = False,
          targets: 'list[str]' = None,
          fallback_after_test: bool = False,
          mode: str = 'debug') -> None:
    """Orchestrate the full pipeline."""
    build_dir = build_dir.resolve()
    f2c_temp = build_dir / 'f2c_temp'
    log_dir = build_dir / 'f2c_log'
    fflags, cxxflags = _get_flags(mode)

    # ── Clean ──
    if clean and build_dir.exists():
        print("[CLEAN] Removing build directory ...")
        shutil.rmtree(build_dir)

    build_dir.mkdir(parents=True, exist_ok=True)

    # Always start with a clean f2c_log directory
    if log_dir.exists():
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

    # Auto-enable f2c when clean or f2c_temp missing/empty
    has_cpp = bool(f2c_temp.exists() and list(f2c_temp.rglob("*.cpp")))
    f2c_auto = clean or not has_cpp
    pipeline_log = None
    if f2c or f2c_auto:
        if f2c_auto and not f2c:
            print("[CONVERT] Auto-enabled (--clean or missing f2c_temp/)")
        done_sentinel = f2c_temp / '_pipeline_done'
        if not done_sentinel.exists() or clean:
            pipeline_log = run_pipeline(sources, f2c_temp, jobs)
            organize_pipeline_output(f2c_temp, stem_to_subdir)
            done_sentinel.touch()
        else:
            print("[CONVERT] Pipeline already done — skipping (use --clean to re-run)")
    else:
        print("[CONVERT] Skipped (use --f2c to re-run). Using existing f2c_temp/ ...")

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


    # Categorize: look in f2c_temp/{mis,mds,bd}/ + cross-check pipeline log
    success_src_subdir: list[tuple[Path, str]] = []
    fallback_srcs: list[Path] = []
    for src in sources:
        sub = stem_to_subdir[src.stem]
        # Exclude if pipeline logged [FAIL] (even if a .cpp stub exists)
        if src.stem in pipeline_failed:
            fallback_srcs.append(src)
            continue
        cpp = f2c_temp / sub / (src.stem + '.cpp')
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
        # Parse each target: "mis/adr" → ("mis", "adr") or just "adr" → (None, "adr")
        parsed: 'list' = []  # list of (subdir or None, stem)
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
        # Warn about targets that have no .cpp (pipeline failed)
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

    # Load or initialize state
    if resume:
        converted, prev_failures = _load_state(build_dir)
        print(f"  Resuming: {len(converted)} already converted, "
              f"{len(prev_failures)} previously reverted")
        resume_from = ''
    else:
        converted: set[str] = set()
        prev_failures: list[dict] = []
        resume_from = ''

    # Restore .cpp files for already-converted items (critical for --resume).
    # For each converted stem, copy .cpp/.h from f2c_temp into build subdir.
    for stem in list(converted):
        if stem not in stem_to_subdir:
            continue
        sub = stem_to_subdir[stem]
        src_cpp = f2c_temp / sub / f'{stem}.cpp'
        dst_cpp = build_dir / sub / f'{stem}.cpp'
        if src_cpp.exists() and not dst_cpp.exists():
            shutil.copy2(str(src_cpp), str(dst_cpp))
            src_h = f2c_temp / sub / f'{stem}.h'
            if src_h.exists():
                dst_h = build_dir / sub / f'{stem}.h'
                if not dst_h.exists():
                    shutil.copy2(str(src_h), str(dst_h))

    # Write initial converted.txt + Makefiles
    (build_dir / 'converted.txt').write_text(
        '\n'.join(sorted(converted)) + '\n')
    regenerate_makefiles(build_dir, converted, fflags, cxxflags)
    print(f"  Current .cpp count: {len(converted)}")
    print(f"  Candidates to test:  {len(success_src_subdir)}")

    # ── Incremental test ──
    _init_summary(build_dir)
    new_successes = []
    if success_src_subdir:
        print()
        print(f"  Testing {len(success_src_subdir)} files one by one ...")
        print(f"  (each: build + benchmark; failures logged to {log_dir}/)")
        print()

        final_converted, new_failures, new_successes = incremental_test(
            success_src_subdir, build_dir, converted, f2c_temp, jobs,
            keep_going=keep_going, resume_from=resume_from,
            fallback_after_test=fallback_after_test,
            copilot=copilot,
            fflags=fflags, cxxflags=cxxflags)

        all_failures = prev_failures + new_failures
    else:
        final_converted = converted
        all_failures = prev_failures

    # ── Save final state ──
    _save_state(build_dir, final_converted, all_failures)
    (build_dir / 'converted.txt').write_text(
        '\n'.join(sorted(final_converted)) + '\n')

    # ── Append totals to summary ──
    n_pass = len(new_successes)
    n_fail = len(all_failures)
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
    print(f"  C++ in final build:   {len(final_converted)} files")
    print(f"  Reverted to Fortran:  {len(all_failures)} files")
    if all_failures:
        n_build = sum(1 for f in all_failures if f.get('result') == 'BUILD_FAIL')
        n_time  = sum(1 for f in all_failures if f.get('result') == 'TIMEOUT')
        n_slow  = sum(1 for f in all_failures if f.get('result') == 'SLOW')
        n_crash = sum(1 for f in all_failures if f.get('result') == 'CRASHED')
        n_bench = sum(1 for f in all_failures if f.get('result') == 'BENCHMARK_FAIL')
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
    parser.add_argument('--dry-run', '-n', action='store_true',
                        help='Show what would happen without doing it')
    parser.add_argument('--f2c', action='store_true',
                        help='Run deepf2c pipeline to regenerate .cpp/.h '
                             '(default: skip, use existing f2c_temp/)')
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
    args = parser.parse_args()

    build(Path(args.build_dir), args.jobs,
          clean=args.clean, dry_run=args.dry_run, resume=args.resume,
          f2c=args.f2c, keep_going=args.keep_going,
          copilot=args.copilot,
          targets=args.target or None,
          fallback_after_test=args.fallback_after_test,
          mode=args.mode)


if __name__ == '__main__':
    main()
