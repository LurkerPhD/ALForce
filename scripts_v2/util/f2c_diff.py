#!/usr/bin/env python3
"""
alforce diff — called by CTest to compare Fortran vs C++ executable output.

Usage:
  f2c_diff.py --name <test_name> [--fc <fc_short>]

Returns 0 on match, 1 on mismatch.
Side-by-side diff is printed to stdout.
"""
import argparse
import atexit
import subprocess
import sys
import re
import os
import shutil
import pathlib
import tempfile

_DEFAULT_BUILD_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "build_test"))

# ── Intel oneAPI environment setup (required for ifort-linked executables) ──
_INTEL_ENV = None
# Set from --expect-exit when given; None means "read the source marker".
_ARGS_EXPECT_EXIT = None

def _get_intel_env() -> dict:
    global _INTEL_ENV
    if _INTEL_ENV is not None:
        return _INTEL_ENV
    if os.environ.get("SETVARS_COMPLETED") == "1":
        _INTEL_ENV = {}
        return _INTEL_ENV
    ivar = "/opt/intel/oneapi/setvars.sh"
    if not os.path.isfile(ivar):
        _INTEL_ENV = {}
        return _INTEL_ENV
    try:
        p = subprocess.run(
            ["bash", "-c", f"source '{ivar}' 2>/dev/null; env -0"],
            capture_output=True, timeout=30
        )
        env = {}
        for line in p.stdout.decode('utf-8', errors='replace').split("\0"):
            if "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
        _INTEL_ENV = env
    except Exception:
        _INTEL_ENV = {}
    return _INTEL_ENV

def resolve_cpp_exe(name: str) -> str:
    return os.path.join(_build_dir(), "gen", name, f"f2c_{name}_cpp")

def resolve_fort_exe(name: str, fc: str) -> str:
    return os.path.join(_build_dir(), "gen", name, f"f2c_{name}_{fc}")

def _build_dir() -> str:
    global _ARGS_BUILD_DIR
    try:
        return _ARGS_BUILD_DIR
    except NameError:
        return _DEFAULT_BUILD_DIR

def _gen_dir(name: str) -> str:
    return os.path.join(_build_dir(), "gen", name)

def save_diff(name: str, diffs: list, fort_exe: str, cpp_exe: str, fc: str):
    """Save diff artifacts to gen/<name>/ on mismatch."""
    gen = _gen_dir(name)
    os.makedirs(gen, exist_ok=True)

    diff_lines = []
    diff_lines.append(f"DIFF: {name}")
    diff_lines.append("")
    diff_lines.append(f"  Differences ({len(diffs)} total):")
    diff_lines.append("")
    # Build side-by-side table
    rows = []
    for lineno, gl, bl in diffs:
        if lineno is None:
            rows.append(("...", str(gl), str(bl)))
        else:
            rows.append((str(lineno), str(gl), str(bl)))
    # Side by side: gl = gen_text (C++), bl = base_text (Fortran)
    diff_lines.append("  Line  C++                                        | Fortran")
    diff_lines.append("  ----- ---------------------------------------- | ----------------------------------------")
    for lineno, gl, bl in rows:
        gg = gl.replace('\n', '\\n')[:40]
        bb = bl.replace('\n', '\\n')[:40]
        diff_lines.append(f"  {lineno:>5}  {gg:<40} | {bb:<40}")
    diff_lines.append("  ----- ---------------------------------------- | ----------------------------------------")
    diff_path = os.path.join(gen, f"{name}_diff.txt")
    with open(diff_path, "w") as f:
        f.write("\n".join(diff_lines) + "\n")

    # Copy executables
    import shutil
    for src, dst_name in [(fort_exe, f"{name}_{fc}"),
                           (cpp_exe,  f"{name}_cpp")]:
        if os.path.isfile(src):
            dst = os.path.join(gen, dst_name)
            # Only copy if different (avoid unnecessary writes)
            if not os.path.isfile(dst) or os.path.getsize(src) != os.path.getsize(dst):
                shutil.copy2(src, dst)

def isolated_run_dir(exe: str) -> str:
    """A directory a test executable runs in, emptied and restocked.

    Every test used to inherit the build root as its cwd, so a file one
    program created was visible to every other program of the configuration --
    including the other half of the same test.  Measured with a five-line
    program: gfortran CREATES `fort.12` when a READ touches an unconnected
    unit, so whichever half ran first decided what the other observed.

    Three things have to be true of the replacement directory:

    * EMPTIED first.  One that survives between runs carries the previous
      build's `fort.N`, and a fixed runtime then reproduces the old answer --
      which is exactly what happened while this was being written.
    * RESTOCKED with what the test READS.  A mixed-build test opens
      `data/<test>/cards.txt`, a path relative to the build root that its
      CMakeLists populates; isolating the run broke it and the reference
      produced no capture at all.  `data/` is linked (nothing writes to it),
      and the bare `input.txt` samples are copied.
    * Anchored on the EXECUTABLE's directory, so the caller's cwd cannot change
      which directory is meant.  `verify.py` receives its paths from ninja as
      given on the command line, i.e. relative.

    The executable path is also made ABSOLUTE for the caller's benefit: `cwd=`
    changes what a relative program path resolves against.
    """
    parent = os.path.dirname(os.path.abspath(exe))
    os.makedirs(parent, exist_ok=True)
    d = tempfile.mkdtemp(prefix=f".cwd_{os.path.basename(exe)}_", dir=parent)
    atexit.register(shutil.rmtree, d, True)
    # The build root is three levels up from `gen/<test>/<exe-dir>`; fall back
    # to walking up looking for `data/`, so a differently-shaped tree still
    # works rather than silently restocking nothing.
    _p = pathlib.Path(os.path.abspath(exe)).parent
    for _cand in (_p.parent.parent, _p.parent, _p):
        _data = _cand / "data"
        if _data.is_dir():
            try:
                (pathlib.Path(d) / "data").symlink_to(_data)
            except OSError:
                pass                     # a host that forbids links
            break
    _samples = pathlib.Path(__file__).resolve().parents[2] / "tests" \
        / "input_file_sample"
    if _samples.is_dir():
        for _f in _samples.iterdir():
            if _f.is_file():
                shutil.copy2(_f, os.path.join(d, _f.name))
    return d


def run_exe(path: str, timeout: int = 60, expect: int = 0,
            reference_failed: bool = False,
            cwd: "str | None" = None) -> tuple[bool, str]:
    """Run an executable; (ok, stdout).

    WHAT A TEST'S EXIT STATUS MEANS.  The status a test ends with is part of
    what it asserts, and it is per test: `STOP 2345` terminates deliberately
    and exits 41, `STOP 'Break'` exits 0, and an ordinary program exits 0.  So
    the expected status is declared by the test (an ``F2C_EXPECT_EXIT n``
    marker in its source, threaded here as *expect*) and defaults to 0.

    A CRASH IS STILL A FAILURE, and this must not be loosened to get the
    above.  A program killed by a signal has produced no record, and Python
    reports that as a NEGATIVE status (SIGABRT -> -6, SIGSEGV -> -11), which
    can never equal an expected status — expected values are non-negative.  So
    two crashes can never compare as equal, whatever the marker declares.  That
    is the hole closed by 22613f33 ("a crashed program is a FAILURE, not output
    to compare"), kept closed.

    stderr is NOT part of the record.  It is an implementation detail of the
    compiler and runtime that alforce does not reproduce: for `STOP 2345`
    gfortran writes "STOP 2345" and ifort writes "2345".  Comparing it would
    demand byte-identical diagnostics, and folding it into the text would let
    two different crashes compare equal whenever their messages resemble each
    other.  stdout is what the program produced; stderr is diagnostics.

    *reference_failed* says the reference compiler's own run of this test
    ended nonzero, i.e. THE REFERENCE COULD NOT PASS ITS OWN TEST.  Fortran
    fixes only the PARTITION of a process exit status (F2018 5.3.3, 11.4:
    normal termination zero, error termination a "processor-dependent nonzero
    value"), so in that state the status carries no information about what
    the program should do, and it is not used as a criterion in EITHER
    direction.  Two measured cases force the symmetry:

    * gap_dg_minval_parameter_1 asserts the standard's CHARACTER identity for
      an all-false mask (``minval(c, dim=1, mask=c>"g")``).  gfortran answers
      it and so does the C++; ifort's reference exits 17.  Requiring the C++
      to reproduce that failure would make a compiler bug the specification.
    * gap_dg_nosigned_zero_1 asserts ``SIGN(-0.0)``, where the two compilers
      differ BY DESIGN (``intrinsics.h`` documents the per-compiler rule the
      transpiler reproduces).  The C++ exits 2 exactly as ifx's reference
      does.  Requiring a clean exit would demand the C++ stop being ifx.

    So a clean exit is accepted, and a nonzero one is accepted; a CRASH is
    still a failure (returned above), and the golden TEXT is still compared
    by the caller.  What is skipped is one number that the reference itself
    could not honour.
    """
    env = os.environ.copy()
    intel = _get_intel_env()
    if intel:
        for k, v in intel.items():
            if k in ("LD_LIBRARY_PATH", "PATH", "LIBRARY_PATH"):
                env[k] = v
    try:
        # ABSOLUTE, because cwd= changes what a relative path resolves against.
        # A caller that passed `gen/<t>/prog` got FileNotFoundError once the
        # process was moved into gen/<t>/cpp/ (measured: verify.py's verdict
        # came back DIFF on a case whose outputs were byte-identical).
        p = subprocess.run([os.path.abspath(path)], capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env,
                           cwd=cwd)
        out = p.stdout.decode('utf-8', errors='replace')
        err = ''
        if p.stderr:
            err = p.stderr.decode('utf-8', errors='replace').strip()
        if p.returncode < 0:
            detail = f'killed by signal {-p.returncode}'
            if err:
                detail += ': ' + err.splitlines()[0][:200]
            return False, detail
        # A RUNTIME ERROR's status is the native runtime's property, not the
        # language's: an unterminated list-directed READ against end-of-file
        # exits 2 under gfortran and 24 under ifort (both measured, stable
        # across i4/i8).  Pinning one literal would fail the reference build
        # itself, and the status IS the assertion for that shape -- the
        # pre-fix runtime returned iostat = -1 instead of terminating, which
        # made the cget36/cget38 loop spin and write 2.5 GB.  So a declared
        # expectation compares ZERO / NON-ZERO: the deliberate `STOP 2345`
        # cases are unchanged (41 != 0 and it is still not zero), and nothing
        # that ended cleanly can pass a test that declares a failure status.
        #
        # A REFERENCE THAT COULD NOT PASS ITS OWN TEST makes its exit status
        # informationless (see the docstring), so it is not a criterion in
        # either direction.  A CRASH never reaches here -- that returned above.
        if reference_failed:
            return True, out
        if (p.returncode != expect if expect == 0 else p.returncode == 0):
            detail = f'exit {p.returncode}, expected {expect}'
            if err:
                detail += ': ' + err.splitlines()[0][:200]
            return False, detail
        return True, out
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)

# ═══════════════════════════════════════════════════════════════════
#  Output filtering & fuzzy numerical comparison
#
#  Delegated to scripts_v2/edd/compare.py.  This WAS the third copy of an
#  algorithm that also lived in the NASTRAN and MYSTRAN benchmark programs.
#  The primitives are identical; only the volatile-line lists differed, and
#  that is now an argument.  Those programs are gone.  See
#  tests/unit/test_the_comparison_matches_the_scripts_it_replaces.py, which
#  pins the behaviour against a recording of them.
#
#  The wrappers stay because CTest calls this file by path and because the
#  names are this module's own: `filter_lines` takes LINES here, not text.
# ═══════════════════════════════════════════════════════════════════

# This file runs as a SCRIPT (CTest invokes it by path), so neither the repo
# root (which holds `scripts_v2`) nor the submodule (which holds `alcorpora`)
# is on sys.path yet.  Both are needed: the shared primitives live in
# `alcorpora.verify.compare` inside the ALCorpora submodule — the same place
# `scripts_v2/__init__.py` points at, but a path-invoked script never imports
# the package, so it has to point there itself.
_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(_here, '..')))
sys.path.insert(0, os.path.join(
    os.path.normpath(os.path.join(_here, '..', '..')), 'ALCorpora'))

from alcorpora.verify.compare import lockstep, normalize  # noqa: E402


def filter_lines(lines):
    """Strip noise lines; normalise whitespace."""
    return normalize(''.join(lines), drop=())


def compare_outputs(gen_text, base_text, rtol=0.05):
    """Line-by-line comparison with fuzzy numerical matching.

    Returns (match, diffs) where diffs is a list of
    (lineno, gen_line, base_line) tuples, matching the benchmark runner's format.
    """
    diffs = lockstep(gen_text, base_text, drop=(), rtol=rtol, max_diffs=20)
    return (len(diffs) == 0, diffs)

def _test_dir() -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(script_dir, "..", ".."))

def _cache_txt_path(name: str, fc: str, int8_suffix: str) -> str:
    """Cached Fortran output .txt — centralized in tests/cache/.

    A cache file is written ONLY after a diff PASS (see main()), so it is
    always a *verified* reference output.  Entries that look like a runtime
    failure (stale garbage from the pre-PASS-cache era, e.g. generated under
    a wrong cwd) are treated as absent so the Fortran executable is re-run.
    """
    return os.path.join(_test_dir(), "tests", "cache",
                        f"{name}_{fc}{int8_suffix}.txt")

# Error-signature markers in a cache .txt that prove it is NOT a valid
# Fortran reference (e.g. the executable ran in a cwd without its input
# files: "Cannot open file 'cards.txt'" / "forrtl: severe (29)").
_BAD_CACHE_PATTERNS = (
    'Cannot open file',
    'Fortran runtime error',
    'forrtl:',
    'severe (',
    'Error termination',
    'file not found',
)

def _cache_looks_bad(text: str) -> bool:
    """True when cached Fortran output is actually a runtime failure text."""
    return any(p in text for p in _BAD_CACHE_PATTERNS)

# ── F2C_EXPECT_EXIT: the exit status a test asserts ──────────────────────
# Written as a comment marker in the test source, the same way NEEDS_* is:
#   ! F2C_EXPECT_EXIT 41              (STOP 2345)
#   ! F2C_EXPECT_EXIT(gfortran) 0     (only when the two compilers differ)
# Read here rather than passed on the command line so the assertion lives
# next to the program that makes it, and a copy of a test carries it along.
#
# WHY A COMPILER KEY EXISTS.  Fortran does not fix the process exit status of
# anything but an explicit integer stop-code: F2018 11.4 and 5.3.3 say only
# that an integer stop-code is *recommended* to become the exit status, that
# character/absent stop-codes and end-program are *recommended* to be zero,
# and that ERROR STOP and every other error termination are *recommended* to
# be a "processor-dependent nonzero value".  A runtime error therefore exits 2
# under gfortran and 24 under ifort and both are conforming -- the compilers
# really do differ, so an assertion about such a case has to name the compiler
# it is asserting for.  An unkeyed marker states the same value for every
# compiler and remains the common case.
_EXPECT_RE = re.compile(
    r'F2C_EXPECT_EXIT(?:\(\s*([A-Za-z0-9_+]+)\s*\))?\s+(\d+)')

def declared_exit(name: str, fc: str = None) -> "int | None":
    """The exit status *name*'s source declares for compiler *fc*, or None.

    None means the source asserts nothing and the caller supplies the default.
    A marker keyed to *fc* beats an unkeyed one; markers keyed to other
    compilers are ignored, which is the whole point of the key.
    """
    if _ARGS_EXPECT_EXIT is not None:
        return _ARGS_EXPECT_EXIT
    generic = None
    specific = None
    root = _test_dir()
    for sub in ("e2e_single", "e2e_multi"):
        d = os.path.join(root, "tests", sub)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            stem = fn.rsplit('.', 1)[0]
            if stem != name:
                continue
            try:
                with open(os.path.join(d, fn), errors='replace') as f:
                    found = _EXPECT_RE.findall(f.read())
            except OSError:
                continue
            for comp, value in found:
                if not comp:
                    generic = int(value)
                elif fc and comp.lower() == fc.lower():
                    specific = int(value)
    return specific if specific is not None else generic

def read_expected_exit(name: str, fc: str = None) -> int:
    """The exit status *name* asserts for compiler *fc*, or 0.

    Looks in tests/e2e_single (and e2e_multi) for a file whose stem is *name*.
    A test that declares nothing asserts the default, a clean exit 0.
    """
    declared = declared_exit(name, fc)
    return 0 if declared is None else declared

def main():
    p = argparse.ArgumentParser(description="ALForce diff runner")
    p.add_argument("--name", required=True, help="Test name")
    p.add_argument("--fc", default="gfortran", help="Fortran compiler short name")
    p.add_argument("--build-dir", default=_DEFAULT_BUILD_DIR,
                   help="Build directory (default: %(default)s)")
    p.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes (Fortran -i8)")
    p.add_argument("--expect-exit", type=int, default=None,
                   help="Override the exit status this test asserts.  Default: "
                        "the source's F2C_EXPECT_EXIT marker, else 0.  A signal "
                        "death fails whatever this says.")
    args = p.parse_args()
    global _ARGS_BUILD_DIR, _ARGS_EXPECT_EXIT
    _ARGS_BUILD_DIR = args.build_dir
    _ARGS_EXPECT_EXIT = args.expect_exit

    fort_exe = resolve_fort_exe(args.name, args.fc)
    cpp_exe  = resolve_cpp_exe(args.name)
    int8_suffix = "_i8" if args.int8 else "_i4"
    expected_exit = read_expected_exit(args.name, args.fc)

    # Get Fortran output: from cached .txt (a verified PASS reference) or
    # by running the Fortran executable.  A cache that looks like a runtime
    # failure is ignored so the executable is re-run — the reference must
    # never be a poisoned error message.
    cache_path = _cache_txt_path(args.name, args.fc, int8_suffix)
    out_f = None
    if os.path.isfile(cache_path):
        with open(cache_path, errors='replace') as f:
            out_f = f.read()
        if _cache_looks_bad(out_f):
            out_f = None

    # Each half runs in a directory of its OWN under the executable's own gen
    # dir, never in the shared build root.  Two programs sharing a cwd see each
    # other's files, and that is not theoretical: gfortran CREATES `fort.12`
    # when a READ touches an unconnected unit (measured with a 5-line program),
    # so whichever half ran first decided what the other one observed.  This
    # is the same isolation emit_out.py/verify.py apply on the e2e path.
    _isolated = isolated_run_dir

    def _fresh_reference():
        """Run the reference executable; None when there is none to run."""
        if not os.path.isfile(fort_exe):
            return None
        ok, out = run_exe(fort_exe, expect=expected_exit,
                          cwd=_isolated(fort_exe))
        if not ok:
            print(f"FAIL: Fortran runtime error: {out[:600]}", file=sys.stderr)
            sys.exit(1)
        return out

    from_cache = out_f is not None
    if out_f is None:
        out_f = _fresh_reference()
        if out_f is None:
            print(f"FAIL: Fortran exe not found and no valid cached {cache_path}",
                  file=sys.stderr)
            sys.exit(1)

    if not os.path.isfile(cpp_exe):
        print(f"FAIL: C++ executable not found: {cpp_exe}", file=sys.stderr)
        sys.exit(1)

    ok_c, out_c = run_exe(cpp_exe,  expect=expected_exit, cwd=_isolated(cpp_exe))
    if not ok_c:
        print(f"FAIL: C++ runtime error: {out_c[:600]}", file=sys.stderr)
        sys.exit(1)

    matched, diffs = compare_outputs(out_c, out_f)

    # The cache is a FAST PATH, not the authority.  A cached reference can be
    # stale in a way no content check can see: it was written under the old
    # judge, which folded the reference's stderr into the record, so a test
    # whose program writes to stderr carries text in its cache that the record
    # no longer has.  Such a cache can never self-correct — a PASS is what
    # rewrites it — so a mismatch falls back to running the reference NOW and
    # comparing against that.  The fresh reference wins; the cache is rewritten
    # from it.  A genuine difference re-runs one process and still fails.
    if not matched and from_cache:
        fresh = _fresh_reference()
        if fresh is not None:
            matched, diffs = compare_outputs(out_c, fresh)
            if matched:
                out_f = fresh

    if matched:
        # PASS: persist the verified Fortran reference.  Writing only here
        # guarantees a cache file always holds output that matched the C++
        # translation — a poisoned/erroneous reference can never be cached.
        # The cache dir may have been removed wholesale (rm -rf tests/cache);
        # recreate it so a fresh run can persist its first references.
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w") as f:
            f.write(out_f)
        print(f"PASS: {args.name}")
        sys.exit(0)
    else:
        print(f"FAIL: {args.name}")

        # Save artifacts
        save_diff(args.name, diffs, fort_exe, cpp_exe, args.fc)

        # Print diff (side by side)
        print()
        print(f"  Differences ({len(diffs)} total):")
        print()
        print("  Line  C++                                        | Fortran")
        print("  ----- ---------------------------------------- | ----------------------------------------")
        for lineno, gl, bl in diffs[:10]:
            if lineno is None:
                print(f"    ... {gl} {bl}")
            else:
                gg = gl[:40].replace('\n', '\\n') if gl else ''
                bb = bl[:40].replace('\n', '\\n') if bl else ''
                print(f"  {str(lineno):>5}  {gg:<40} | {bb:<40}")
        print()

        gen = _gen_dir(args.name)
        print(f"\n  Diff saved: {os.path.join(gen, args.name + '_diff.txt')}")
        sys.exit(1)

if __name__ == "__main__":
    main()
