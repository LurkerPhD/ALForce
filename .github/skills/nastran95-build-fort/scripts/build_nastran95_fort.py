#!/usr/bin/env python3
"""
NASTRAN-95 Out-of-Source Build Script
=======================================
Builds the NASTRAN-95 finite element analysis program completely
out-of-source, leaving the source tree untouched.

Strategy: Creates build/mis/, build/bd/, build/mds/ directories.
For the MIS library (1675 files), we symlink all .f files into the
build directory to avoid fighting with GNU Make's VPATH limitations.
For MDS and BD, we use explicit source paths in compilation rules.

Usage:
    python tools/build.py                        # Build in default build/ directory (debug)
    python tools/build.py --build-dir /path      # Custom build directory
    python tools/build.py --clean                # Clean build artifacts
    python tools/build.py --jobs 4               # Parallel build
    python tools/build.py --mode release         # Release build
    python tools/build.py --mode debug           # Debug build
"""

import sys
import shutil
import hashlib
import subprocess
import argparse
import time
from pathlib import Path
from os import cpu_count

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_ROOT = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
SOURCE_MIS   = NASTRAN_ROOT / 'source' / 'mis'
SOURCE_MDS   = NASTRAN_ROOT / 'source' / 'mds'
SOURCE_BD    = NASTRAN_ROOT / 'source' / 'bd'

def _get_fflags(mode: str) -> str:
    # Return Fortran flags for the given build mode.
    base = ' '.join([
        '-fno-range-check', '-fno-automatic', '-fcray-pointer',
        '-fallow-argument-mismatch', '-fallow-invalid-boz',
    ])
    if mode == 'release':
        return f'-O2 -w {base}'
    else:  # debug
        return f'-g -w {base}'


def build_mis_library(build_mis, jobs, fflags, log_dir):
    """
    Build libnastran.a out-of-source by symlinking source files
    into the build directory and running make there.
    """
    build_mis.mkdir(parents=True, exist_ok=True)

    # Symlink ALL files from source/mis/ into build/mis/ (needed for .com includes)
    for src in SOURCE_MIS.iterdir():
        dst = build_mis / src.name
        if not dst.exists():
            dst.symlink_to(src)

    # Generate Makefile for the build directory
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
    with open(makefile, 'w') as f:
        f.write(content)

    log_file = log_dir / 'build.log'
    print(f"[BUILD] Building libnastran.a (MIS library)... (log: {log_file})")
    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs)], cwd=build_mis,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    with open(log_file, 'w') as f:
        f.write(f"=== MIS library (libnastran.a) ===\n{result.stdout}")
    if result.returncode != 0:
        lines = result.stdout.strip().split('\n')
        for line in lines[-30:]:
            print(f"  {line}")
        print("[BUILD] ERROR: MIS library build failed!")
        sys.exit(1)
    print(f"[BUILD] libnastran.a built successfully ({build_mis / 'libnastran.a'})")


def build_bd_objects(build_bd, jobs, fflags, log_dir):
    """
    Compile Block Data files from source/bd/ into build/bd/.
    """
    build_bd.mkdir(parents=True, exist_ok=True)
    bd_files = sorted(f.name for f in SOURCE_BD.iterdir() if f.suffix == '.f')

    print(f"[BUILD] Compiling {len(bd_files)} Block Data files...")

    # Generate Makefile with explicit source paths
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
    with open(makefile, 'w') as f:
        f.write(content)

    log_file = log_dir / 'build.log'
    print(f"    log: {log_file}")

    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs)], cwd=build_bd,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    with open(log_file, 'a') as f:
        f.write(f"\n=== Block Data objects ===\n{result.stdout}")
    if result.returncode != 0:
        lines = result.stdout.strip().split('\n')
        for line in lines[-20:]:
            print(f"  {line}")
        print("[BUILD] ERROR: Block Data compilation failed!")
        sys.exit(1)
    print(f"[BUILD] Block Data objects compiled ({build_bd}/)")


def build_executables(build_mds, build_bd, build_mis, jobs, fflags, log_dir):
    """
    Build NASTRAN executables out-of-source.
    MDS source files are symlinked, BD objects are referenced from build_bd/.
    """
    build_mds.mkdir(parents=True, exist_ok=True)

    # Symlink ALL files from source/mds/ into build/mds/ (needed for .com includes)
    for src in SOURCE_MDS.iterdir():
        dst = build_mds / src.name
        if not dst.exists():
            dst.symlink_to(src)

    LIBNASTRAN = (build_mis / 'libnastran.a').as_posix()
    BDDIR = build_bd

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
        (BDDIR / (f.stem + '.o')).as_posix()
        for f in SOURCE_BD.iterdir() if f.suffix == '.f'
    )

    ff_objs = ['dbmstf.o', 'dummy.o', 'k2b.o', 'khrbcd.o', 'khrfn1.o',
               'errtrc.o', 'cputim.o', 'waltim.o']

    all_nastran_objs = ' '.join(nastran_objs + bd_objs + ['text77.o'])

    makefile = build_mds / 'Makefile'
    content = f"""DELETE = rm -f
FC = gfortran
FFLAGS += {fflags}

NASTTRAN_OBJS = {' '.join(nastran_objs)}
BD_OBJS = {' '.join(bd_objs)}
FF_OBJS = {' '.join(ff_objs)}
LIBNASTRAN = {LIBNASTRAN}

default: nastran
all: nastran chkfil ff nastplot

nastran: nastran.f90 $(NASTTRAN_OBJS) $(BD_OBJS) text77.o
\t$(FC) $(FFLAGS) -o $@ $< $(NASTTRAN_OBJS) $(BD_OBJS) text77.o $(LIBNASTRAN)

chkfil: chkfil.f
\t$(FC) $(FFLAGS) -o $@ $<

ff: ff.f $(FF_OBJS)
\t$(FC) $(FFLAGS) -o $@ $< $(FF_OBJS) $(LIBNASTRAN)

nastplot: nastplot.f
\t$(FC) $(FFLAGS) -o $@ $<

%.o: %.f
\t$(FC) $(FFLAGS) -c -o $@ $<

.PHONY: clean distclean
distclean: clean
\t-$(DELETE) nastran chkfil ff nastplot
clean:
\t-$(DELETE) *.o
"""
    with open(makefile, 'w') as f:
        f.write(content)

    log_file = log_dir / 'build.log'
    print(f"[BUILD] Building NASTRAN executables... (log: {log_file})")
    result = subprocess.run(
        ['make', 'VERBOSE=1', '-j', str(jobs), 'all'], cwd=build_mds,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    with open(log_file, 'a') as f:
        f.write(f"\n=== MDS executables ===\n{result.stdout}")
    if result.returncode != 0:
        lines = result.stdout.strip().split('\n')
        for line in lines[-30:]:
            print(f"  {line}")
        print("[BUILD] ERROR: MDS executables build failed!")
        sys.exit(1)
    print("[BUILD] NASTRAN executables built successfully")


def _file_sha256(path: Path) -> str:
    """Compute SHA-256 hash of a file, returning hex digest."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


BUILD_TAG_FILENAME = ".build_tag"


def _update_build_tag(build_dir, clean_first):
    """Write a build-tag file recording the binary hash and build time.

    The tag file contains:
      BINARY_HASH=<sha256 of the nastran executable>
      BUILD_TIME=<timestamp>

    On subsequent builds, compares the current binary hash against the
    recorded hash. Only updates the timestamp when the binary changed
    (i.e., a rebuild produced a different executable).

    Always updates on --clean (fresh build).
    """
    tag_file = build_dir / BUILD_TAG_FILENAME
    nastran_exe = build_dir / 'mds' / 'nastran'
    # Fallback: also check bin/ (some setups copy there after build)
    if not nastran_exe.exists():
        nastran_exe = build_dir / 'bin' / 'nastran'

    if not nastran_exe.exists():
        print(f"[BUILD] WARNING: nastran binary not found at {build_dir / 'mds' / 'nastran'} — skipping build tag")
        return False

    current_hash = _file_sha256(nastran_exe)

    if not clean_first and tag_file.exists():
        prev_hash = ""
        for line in tag_file.read_text().splitlines():
            if line.startswith("BINARY_HASH="):
                prev_hash = line.split("=", 1)[1]
                break
        if current_hash == prev_hash:
            # Binary unchanged — skip updating the tag
            return False

    # Write the tag with hash and timestamp
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    tag_file.write_text(f"BINARY_HASH={current_hash}\nBUILD_TIME={timestamp}\n")
    print(f"[BUILD] Build tag updated: {timestamp} (hash={current_hash[:12]}...)")
    return True


def build(build_dir, jobs, clean_first=False, mode='debug'):
    """Perform the out-of-source build."""
    build_dir = Path(build_dir).resolve()
    build_mis = build_dir / 'mis'
    build_mds = build_dir / 'mds'
    build_bd  = build_dir / 'bd'
    build_bin = build_dir / 'bin'
    fflags = _get_fflags(mode)
    log_dir = build_dir / 'f2c_log'

    # Clean if requested
    if clean_first and build_dir.exists():
        print("[BUILD] Cleaning build directory...")
        shutil.rmtree(build_dir)

    # Create directories
    for d in [build_mis, build_mds, build_bd, build_bin]:
        d.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    # Step 1: Build MIS library
    build_mis_library(build_mis, jobs, fflags, log_dir)

    # Step 2: Compile BD objects
    build_bd_objects(build_bd, jobs, fflags, log_dir)

    # Step 3: Build executables
    build_executables(build_mds, build_bd, build_mis, jobs, fflags, log_dir)

    # Copy executables to build/bin/ and project executables/
    project_bin = PROJECT_ROOT / 'build_nastran' / 'nastran_fort' / 'bin'
    project_bin.mkdir(parents=True, exist_ok=True)
    for exe in ['nastran', 'chkfil', 'ff', 'nastplot']:
        src = build_mds / exe
        if src.exists():
            shutil.copy2(str(src), str(build_bin / exe))
            shutil.copy2(str(src), str(project_bin / exe))
            print(f"[BUILD] Installed {exe}")

    # Write build tag (hash of nastran binary)
    _update_build_tag(build_dir, clean_first)

    print(f"[BUILD] Build complete! Executables in {build_bin}/")
    print(f"[BUILD] Also copied to {project_bin}/")


def main():
    parser = argparse.ArgumentParser(
        description='NASTRAN-95 Out-of-Source Build Script')
    parser.add_argument('--build-dir', '-b', default=None,
                        help='Build directory (default: NASTRAN_ROOT/build)')
    parser.add_argument('--jobs', '-j', type=int, default=cpu_count(),
                        help=f'Number of parallel jobs (default: {cpu_count()})')
    parser.add_argument('--clean', '-c', action='store_true',
                        help='Clean build directory before building')
    parser.add_argument('--mode', '-m', choices=['debug', 'release'],
                        default='debug',
                        help='Build mode: debug (-O0 -g) or release (-O2)'
                             ' (default: debug)')
    args = parser.parse_args()

    build_dir = Path(args.build_dir) if args.build_dir else PROJECT_ROOT / 'build_nastran' / 'nastran_fort'
    build(build_dir, args.jobs, clean_first=args.clean, mode=args.mode)


if __name__ == '__main__':
    main()
