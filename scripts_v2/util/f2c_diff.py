#!/usr/bin/env python3
"""
deepf2c diff — called by CTest to compare Fortran vs C++ executable output.

Usage:
  f2c_diff.py --name <test_name> [--fc <fc_short>]

Returns 0 on match, 1 on mismatch.
Side-by-side diff is printed to stdout.
"""
import argparse
import subprocess
import sys
import re
import os

_DEFAULT_BUILD_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "build_test"))

# ── Intel oneAPI environment setup (required for ifort-linked executables) ──
_INTEL_ENV = None

def _get_intel_env() -> dict:
    global _INTEL_ENV
    if _INTEL_ENV is not None:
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

def run_exe(path: str, timeout: int = 60) -> tuple[bool, str]:
    """Run an executable; (ok, output).

    A NON-ZERO EXIT IS A FAILURE.  The previous version returned True
    unconditionally and folded stderr into the text it compared, on the
    theory that "some programs produce valid output before crashing".  That
    made a crash invisible to this judge, in the worst possible way:

      * a program that aborts midway still produced output, so the diff it
        was compared against could pass;
      * stderr became part of the compared text, so two DIFFERENT crashes
        whose exception messages resembled each other compared as EQUAL —
        verified: a reference exiting 134 and a generated binary exiting 139
        with similar stderr compared as match=True.

    A crashed program has not produced a record, so there is nothing to
    compare: the caller must see the failure.  stderr is no longer folded
    into the output — it is diagnostics, not the program's stdout record.

    Found by moving a unit test that asserts "the generated program does not
    abort" (R26-12: an uncaught std::invalid_argument from the list-directed
    formatter) into tests/e2e_single, where the assertion became a string
    comparison that a crash satisfies.
    """
    env = os.environ.copy()
    intel = _get_intel_env()
    if intel:
        for k, v in intel.items():
            if k in ("LD_LIBRARY_PATH", "PATH", "LIBRARY_PATH"):
                env[k] = v
    try:
        p = subprocess.run([path], capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        out = p.stdout.decode('utf-8', errors='replace')
        if p.returncode != 0:
            err = ''
            if p.stderr:
                err = p.stderr.decode('utf-8', errors='replace').strip()
            detail = f'abnormal exit {p.returncode}'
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
#  (aligned with benchmark.py)
# ═══════════════════════════════════════════════════════════════════

_FILTER_PATTERNS = [
    r'^\s*$',
]

_FILTERS = [re.compile(p) for p in _FILTER_PATTERNS]

def filter_lines(lines):
    """Strip noise lines; normalise whitespace."""
    out = []
    for line in lines:
        s = line.rstrip('\n').rstrip()
        if not s:
            continue
        if any(flt.search(s) for flt in _FILTERS):
            continue
        out.append(re.sub(r'\s+', ' ', s))
    return out

_FLOAT_RE = re.compile(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|[-+]?\d*\.?\d+')

def _numclose(gen_line, base_line, rtol=0.05, atol=0.5):
    """Fuzzy numerical comparison of two lines (benchmark.py compatible)."""
    if gen_line == base_line:
        return True
    gn = [float(m) for m in _FLOAT_RE.findall(gen_line)]
    bn = [float(m) for m in _FLOAT_RE.findall(base_line)]
    if len(gn) != len(bn) or len(gn) == 0:
        return False
    for g, b in zip(gn, bn):
        if g == b:
            continue
        d = abs(g - b)
        if d <= atol:
            continue
        if d / max(abs(b), abs(g), 1e-30) > rtol:
            return False
    return (re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', gen_line) ==
            re.sub(r'[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?', '#', base_line))

def compare_outputs(gen_text, base_text, rtol=0.05):
    """Line-by-line comparison with fuzzy numerical matching.
    
    Returns (match, diffs) where diffs is a list of
    (lineno, gen_line, base_line) tuples, matching benchmark.py's format.
    """
    gl = filter_lines(gen_text.splitlines(True))
    bl = filter_lines(base_text.splitlines(True))
    diffs = []
    for i in range(max(len(gl), len(bl))):
        if i >= len(gl):
            diffs.append((i, '(missing)', bl[i]))
        elif i >= len(bl):
            diffs.append((i, gl[i], '(missing)'))
        elif gl[i] != bl[i] and not _numclose(gl[i], bl[i], rtol):
            diffs.append((i, gl[i], bl[i]))
        if len(diffs) >= 20:
            diffs.append((None, '...', f'({max(len(gl), len(bl)) - i - 1} more lines)'))
            break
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

def main():
    p = argparse.ArgumentParser(description="DeepF2C diff runner")
    p.add_argument("--name", required=True, help="Test name")
    p.add_argument("--fc", default="gfortran", help="Fortran compiler short name")
    p.add_argument("--build-dir", default=_DEFAULT_BUILD_DIR,
                   help="Build directory (default: %(default)s)")
    p.add_argument("--int8", action="store_true", help="INTEGER is 8 bytes (Fortran -i8)")
    args = p.parse_args()
    global _ARGS_BUILD_DIR
    _ARGS_BUILD_DIR = args.build_dir

    fort_exe = resolve_fort_exe(args.name, args.fc)
    cpp_exe  = resolve_cpp_exe(args.name)
    int8_suffix = "_i8" if args.int8 else "_i4"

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
    if out_f is None:
        if os.path.isfile(fort_exe):
            ok_f, out_f = run_exe(fort_exe)
            if not ok_f:
                print(f"FAIL: Fortran runtime error: {out_f[:120]}", file=sys.stderr)
                sys.exit(1)
        else:
            print(f"FAIL: Fortran exe not found and no valid cached {cache_path}",
                  file=sys.stderr)
            sys.exit(1)

    if not os.path.isfile(cpp_exe):
        print(f"FAIL: C++ executable not found: {cpp_exe}", file=sys.stderr)
        sys.exit(1)

    ok_c, out_c = run_exe(cpp_exe)
    if not ok_c:
        print(f"FAIL: C++ runtime error: {out_c[:120]}", file=sys.stderr)
        sys.exit(1)

    matched, diffs = compare_outputs(out_c, out_f)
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
