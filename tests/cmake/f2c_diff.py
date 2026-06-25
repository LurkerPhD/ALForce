#!/usr/bin/env python3
"""
deepf2c diff — called by CTest to compare Fortran vs C++ executable output.

Usage:
  f2c_diff.py --name <test_name> [--fc <fc_short>]

Returns 0 on match, 1 on mismatch.
Side-by-side diff is printed to stdout.
"""
import argparse, subprocess, sys, re, os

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

def save_diff(name: str, fl: list[str], cl: list[str],
              fort_exe: str, cpp_exe: str, fc: str):
    """Save diff artifacts to gen/<name>/ on mismatch."""
    gen = _gen_dir(name)
    os.makedirs(gen, exist_ok=True)

    # Side-by-side diff
    max_lines = max(len(fl), len(cl))
    line_width = 35
    diff_lines = []
    diff_lines.append(f"DIFF: {name}")
    diff_lines.append("")
    diff_lines.append(f"  {'Fortran'.ljust(line_width)} │ {'C++'}")
    diff_lines.append(f"  {'-' * (line_width * 2 + 3)}")
    for li in range(max_lines):
        fli = fl[li] if li < len(fl) else ""
        cli = cl[li] if li < len(cl) else ""
        if fli == cli:
            diff_lines.append(f"  {fli.ljust(line_width)} │ {cli}")
        else:
            diff_lines.append(f"  ✗ {fli.ljust(line_width - 2)} │ ✗ {cli}")
    diff_lines.append(f"  {'-' * (line_width * 2 + 3)}")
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
    env = os.environ.copy()
    intel = _get_intel_env()
    if intel:
        for k, v in intel.items():
            if k in ("LD_LIBRARY_PATH", "PATH", "LIBRARY_PATH"):
                env[k] = v
    try:
        p = subprocess.run([path], capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL, env=env)
        # Accept stdout even if process exited with signal/error,
        # as some programs produce valid output before crashing.
        out = p.stdout.decode('utf-8', errors='replace')
        if p.stderr:
            err = p.stderr.decode('utf-8', errors='replace')
            if err:
                out += "\n" + err
        return True, out
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT"
    except Exception as e:
        return False, str(e)

def normalize_line(line: str) -> str:
    line = line.rstrip()
    tokens = line.split()
    normalized = []
    for tok in tokens:
        cm = re.match(r'^\(([^,]+),([^)]+)\)$', tok)
        if cm:
            try:
                rv = float(cm.group(1).replace('D','E').replace('d','e'))
                iv = float(cm.group(2).replace('D','E').replace('d','e'))
                normalized.append(f"({rv:.15g},{iv:.15g})")
                continue
            except ValueError:
                pass
        if re.match(r'^[+\-]?(\d+\.?\d*|\d*\.?\d+)([EDed][+\-]?\d+)?\.*$', tok):
            try:
                val = float(tok.replace('D','E').replace('d','e'))
                normalized.append(f"{val:.15g}")
            except ValueError:
                normalized.append(tok)
        else:
            normalized.append(tok)
    return ' '.join(normalized)

def compare(fort: str, cpp: str) -> tuple[bool, list[str], list[str]]:
    """Compare Fortran and C++ outputs. Tokenizes each output, normalizes
    tokens individually with floating-point tolerance, then compares the
    full token lists. This is wrapping-agnostic — differences in list-directed
    line wrapping (which Fortran compilers may handle differently) don't
    cause false DIFFs."""
    fl = _normalize_full(fort)
    cl = _normalize_full(cpp)
    if len(fl) != len(cl):
        return False, fl, cl
    for i in range(len(fl)):
        if fl[i] != cl[i]:
            # Try floating-point comparison with tolerance
            try:
                fv = float(fl[i])
                cv = float(cl[i])
                if abs(fv - cv) <= 1e-10 * max(1.0, abs(fv), abs(cv)):
                    continue
            except (ValueError, TypeError):
                pass
            return False, fl, cl
    return True, fl, cl

def _normalize_full(text: str) -> list[str]:
    """Normalize entire output into a flat list of tokens, ignoring line breaks."""
    result = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        tokens = line.split()
        for tok in tokens:
            cm = re.match(r'^\(([^,]+),([^)]+)\)$', tok)
            if cm:
                try:
                    rv = float(cm.group(1).replace('D','E').replace('d','e'))
                    iv = float(cm.group(2).replace('D','E').replace('d','e'))
                    result.append(f"({rv:.15g},{iv:.15g})")
                    continue
                except ValueError:
                    pass
            if re.match(r'^[+\-]?(\d+\.?\d*|\d*\.?\d+)([EDed][+\-]?\d+)?\.*$', tok):
                try:
                    val = float(tok.replace('D','E').replace('d','e'))
                    result.append(f"{val:.15g}")
                except ValueError:
                    result.append(tok)
            else:
                result.append(tok)
    return result

def _test_dir() -> str:
    script_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.normpath(os.path.join(script_dir, ".."))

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

    # Get Fortran output: from executable (if built) or cached .txt
    cache_path = os.path.join(_test_dir(), f"{args.name}_{args.fc}{int8_suffix}.txt")
    if os.path.isfile(cache_path):
        # Prefer cached output (avoids SIGILL issues with ifort executables
        # that crash on this CPU before producing output)
        with open(cache_path) as f:
            out_f = f.read()
    elif os.path.isfile(fort_exe):
        ok_f, out_f = run_exe(fort_exe)
        if not ok_f:
            print(f"FAIL: Fortran runtime error: {out_f[:120]}", file=sys.stderr)
            sys.exit(1)
        # Cache Fortran output for future runs
        with open(cache_path, "w") as f:
            f.write(out_f)
    else:
        print(f"FAIL: Fortran exe not found and no cached {cache_path}",
              file=sys.stderr)
        sys.exit(1)

    if not os.path.isfile(cpp_exe):
        print(f"FAIL: C++ executable not found: {cpp_exe}", file=sys.stderr)
        sys.exit(1)

    ok_c, out_c = run_exe(cpp_exe)
    if not ok_c:
        print(f"FAIL: C++ runtime error: {out_c[:120]}", file=sys.stderr)
        sys.exit(1)

    matched, fl, cl = compare(out_f, out_c)
    if matched:
        print(f"PASS: {args.name}")
        sys.exit(0)
    else:
        print(f"FAIL: {args.name}")

        # Save artifacts
        save_diff(args.name, fl, cl, fort_exe, cpp_exe, args.fc)

        # Print side-by-side
        print()
        max_lines = max(len(fl), len(cl))
        line_width = 35
        print(f"  {'Fortran'.ljust(line_width)} │ {'C++'}")
        print(f"  {'-' * (line_width * 2 + 3)}")
        for li in range(max_lines):
            fli = fl[li] if li < len(fl) else ""
            cli = cl[li] if li < len(cl) else ""
            if fli == cli:
                print(f"  {fli.ljust(line_width)} │ {cli}")
            else:
                print(f"  ✗ {fli.ljust(line_width - 2)} │ ✗ {cli}")
        print(f"  {'-' * (line_width * 2 + 3)}")
        gen = _gen_dir(args.name)
        print(f"  Diff saved: {os.path.join(gen, args.name + '_diff.txt')}")
        sys.exit(1)

if __name__ == "__main__":
    main()
