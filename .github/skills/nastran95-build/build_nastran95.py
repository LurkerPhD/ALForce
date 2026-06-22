#!/usr/bin/env python3
"""
Build NASTRAN-95 benchmark out-of-source in build_test/nastran_fort/.

Usage (from project root):
  pypy3 .github/skills/nastran95-build/build_nastran95.py              # configure + build
  pypy3 .github/skills/nastran95-build/build_nastran95.py --rebuild    # clean + configure + build
  pypy3 .github/skills/nastran95-build/build_nastran95.py --fc ifort   # use Intel Fortran
  pypy3 .github/skills/nastran95-build/build_nastran95.py -j8          # parallel build
  pypy3 .github/skills/nastran95-build/build_nastran95.py --verbose    # show full output

Never modifies files under benchmarks/NASTRAN-95/.
"""
import sys
import os
import subprocess
import argparse
import shutil
from pathlib import Path
from typing import Optional

# ── Paths ────────────────────────────────────────────────────────────────
# Script lives at .github/skills/nastran95-build/build_nastran95.py
# Walk up 3 levels to reach the project root.
SKILL_DIR = Path(__file__).resolve().parent                 # .github/skills/nastran95-build/
PROJECT_ROOT = SKILL_DIR.parent.parent.parent               # project root (deepf2c)
SOURCE_DIR = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"
BUILD_DIR = PROJECT_ROOT / "build_test" / "nastran_fort"
BINARY_NAME = "nastran"

# ── Compiler flags (must match mis/Makefile.am FFLAGS) ───────────────────
# FFLAGS below are gfortran-specific.  --fc selects the compiler.
DEFAULT_FC = "gfortran"
GFORTRAN_FFLAGS = "-g -w -fno-range-check -fno-automatic -fcray-pointer -std=legacy"

# ── Terminal colors ──────────────────────────────────────────────────────
G = "\033[32m"; R = "\033[31m"; Y = "\033[33m"; C = "\033[36m"; B = "\033[1m"; Z = "\033[0m"
def green(s):  return f"{G}{s}{Z}"
def red(s):    return f"{R}{s}{Z}"
def yellow(s): return f"{Y}{s}{Z}"
def cyan(s):   return f"{C}{s}{Z}"
def bold(s):   return f"{B}{s}{Z}"


# ── Helpers ──────────────────────────────────────────────────────────────

def run(cmd: list[str], cwd: Optional[Path] = None, verbose: bool = False,
        stop_on_error: bool = True, fc: str = DEFAULT_FC) -> int:
    """Run a command, print output in real time. Returns exit code."""
    label = f"[{cwd.name if cwd else '.'}]" if cwd else ""
    print(f"{cyan('>>>')} {bold(' '.join(cmd))} {label}")
    sys.stdout.flush()

    env = os.environ.copy()
    env.setdefault("FC", fc)
    env.setdefault("FFLAGS", GFORTRAN_FFLAGS)

    p = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1, cwd=str(cwd) if cwd else None, env=env,
    )
    assert p.stdout is not None
    for line in p.stdout:
        if verbose:
            print(f"  {line.rstrip()}")
    p.wait()

    if p.returncode != 0:
        print(red(f"  Command failed with exit code {p.returncode}"))
        if stop_on_error:
            sys.exit(p.returncode)
    return p.returncode


def check_prereqs(fc: str = DEFAULT_FC) -> None:
    """Verify required tools are available."""
    missing = []
    if shutil.which(fc) is None:
        missing.append(fc)
    if shutil.which("make") is None:
        missing.append("make")
    for tool in ["autoconf", "automake", "autoreconf"]:
        if shutil.which(tool) is None:
            missing.append(tool)

    if missing:
        print(red(f"Missing required tools: {', '.join(missing)}"))
        sys.exit(1)
    print(f"{green('✓')} Prerequisites OK: {fc}, autoconf, automake, make")


def ensure_configure() -> None:
    """Ensure configure script exists in source dir; run autoreconf if needed."""
    configure_path = SOURCE_DIR / "configure"
    if configure_path.exists():
        print(f"{green('✓')} configure found")
        return

    print(yellow("⚠ configure not found, running autoreconf -fi ..."))
    ret = run(["autoreconf", "-fi"], cwd=SOURCE_DIR)
    if ret != 0 or not configure_path.exists():
        print(red("autoreconf failed or did not produce configure"))
        sys.exit(1)
    print(f"{green('✓')} autoreconf complete")


def configure_build(fc: str, verbose: bool) -> None:
    """Run configure in the build directory (out-of-source)."""
    BUILD_DIR.mkdir(parents=True, exist_ok=True)

    makefile = BUILD_DIR / "Makefile"
    if makefile.exists():
        print(yellow("⚠ Build directory already configured, skipping configure"))
        return

    configure_cmd = [
        str(SOURCE_DIR / "configure"),
        f"FC={fc}",
        f"FFLAGS={GFORTRAN_FFLAGS}",
    ]
    ret = run(configure_cmd, cwd=BUILD_DIR, verbose=verbose, fc=fc)
    if ret != 0:
        if not verbose:
            print(red("Configure failed. Re-running with --verbose:"))
            run(configure_cmd, cwd=BUILD_DIR, verbose=True, fc=fc)
        sys.exit(1)
    print(f"{green('✓')} configure complete ({fc})")


def run_make(jobs: int, verbose: bool, fc: str = DEFAULT_FC) -> None:
    """Run make in the build directory."""
    make_cmd = ["make", f"-j{jobs}"]
    ret = run(make_cmd, cwd=BUILD_DIR, verbose=verbose, fc=fc)
    if ret != 0:
        if not verbose:
            print(red("Build failed. Re-run with --verbose to see errors."))
        sys.exit(1)
    print(f"{green('✓')} make complete")


def verify_binary() -> Path:
    """Find and verify the NASTRAN binary; symlink to canonical location."""
    binary_in_mds = BUILD_DIR / "mds" / BINARY_NAME
    binary_root = BUILD_DIR / BINARY_NAME

    found: Optional[Path] = None
    if binary_in_mds.exists():
        found = binary_in_mds
    elif binary_root.exists():
        found = binary_root
    else:
        for candidate in BUILD_DIR.rglob(BINARY_NAME):
            if candidate.is_file() and os.access(candidate, os.X_OK):
                found = candidate
                break

    if found is None:
        print(red(f"✗ Binary '{BINARY_NAME}' not found after build"))
        sys.exit(1)

    if found != binary_root:
        if binary_root.is_symlink() or binary_root.exists():
            binary_root.unlink()
        binary_root.symlink_to(os.path.relpath(found, BUILD_DIR))
        print(f"  Symlink: {binary_root} -> {found}")

    print(f"{green('✓')} Binary: {found} ({found.stat().st_size / 1024 / 1024:.1f} MB)")
    return found


def setup_rf_symlink() -> None:
    """Symlink rf/ database directory into the build tree for NASTRAN tests."""
    rf_src = SOURCE_DIR / "rf"
    rf_dst = BUILD_DIR / "rf"
    if not rf_src.is_dir():
        print(yellow(f"⚠ rf/ not found at {rf_src}, skipping"))
        return
    if rf_dst.is_symlink():
        rf_dst.unlink()
    elif rf_dst.exists():
        return  # already a real directory, leave it
    rf_dst.symlink_to(os.path.relpath(rf_src, BUILD_DIR))
    print(f"{green('✓')} rf symlink: {rf_dst} -> {rf_src}")


def setup_binary_symlink() -> None:
    """Symlink the built binary into the source tree so nastran.sh can find it.

    nastran.sh and testrunner.sh both look for the binary at
    ../mds/nastran relative to their script location in the source tree.
    Out-of-source build puts it in build_test/nastran_fort/mds/nastran.
    """
    src_dst = SOURCE_DIR / "mds" / BINARY_NAME
    build_bin = BUILD_DIR / "mds" / BINARY_NAME
    if not build_bin.exists():
        print(yellow(f"⚠ Binary not found at {build_bin}, skipping source symlink"))
        return
    if src_dst.is_symlink() or not src_dst.exists():
        if src_dst.is_symlink() or src_dst.exists():
            src_dst.unlink()
        # From benchmarks/NASTRAN-95/mds/ go up 3 levels to project root
        src_dst.symlink_to(os.path.relpath(build_bin, src_dst.parent))
        print(f"{green('✓')} Source binary symlink: {src_dst} -> {build_bin}")
    else:
        print(f"  Binary already exists at {src_dst}, not overwriting")


def clean_build() -> None:
    """Remove the build directory entirely."""
    if BUILD_DIR.exists():
        print(f"{yellow('Cleaning')} {BUILD_DIR} ...")
        shutil.rmtree(BUILD_DIR)
        print(f"{green('✓')} Clean complete")
    else:
        print(f"  Build directory does not exist, nothing to clean")


# ── Main ─────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(
        description="Build NASTRAN-95 benchmark out-of-source",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""
Examples (run from project root):
  %(prog)s                       # configure + build (gfortran)
  %(prog)s --rebuild             # clean + configure + build
  %(prog)s --fc ifort            # use Intel Fortran
  %(prog)s -j8 --verbose         # 8 parallel jobs, full output
        """,
    )
    p.add_argument("-j", "--jobs", type=int, default=os.cpu_count() or 4,
                   help="Parallel make jobs (default: CPU count)")
    p.add_argument("--fc", type=str, default=DEFAULT_FC,
                   help="Fortran compiler (default: %(default)s)")
    p.add_argument("--rebuild", action="store_true",
                   help="Clean and rebuild from scratch")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="Show full compiler output")
    args = p.parse_args()
    fc = args.fc

    if args.rebuild:
        clean_build()

    check_prereqs(fc)

    if not SOURCE_DIR.is_dir():
        print(red(f"Source directory not found: {SOURCE_DIR}"))
        sys.exit(1)
    ensure_configure()

    print(f"\n{bold('Source:')} {SOURCE_DIR}")
    print(f"{bold('Build:')}  {BUILD_DIR}")
    print(f"{bold('Jobs:')}  {args.jobs}")
    print(f"{bold('Compiler:')}  {fc}\n")

    configure_build(fc, args.verbose)
    run_make(args.jobs, args.verbose, fc)
    verify_binary()
    setup_rf_symlink()
    setup_binary_symlink()

    print(f"\n{green(bold('✓ NASTRAN-95 build successful!'))}")


if __name__ == "__main__":
    main()
