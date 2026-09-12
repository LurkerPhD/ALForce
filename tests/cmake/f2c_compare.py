#!/usr/bin/env python3
"""
Compare Fortran and C++ executable output for a single test.
Called by CMake's f2c_<name>_diff target.
Returns exit code 0 on match, 1 on mismatch.
"""
import argparse
import subprocess
import sys
import re
import os

def run_exe(path: str, timeout: int = 60) -> tuple[bool, str]:
    try:
        p = subprocess.run([path], capture_output=True, text=True,
                           timeout=timeout, stdin=subprocess.DEVNULL)
        return True, p.stdout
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
            r_str, i_str = cm.group(1), cm.group(2)
            try:
                r_val = float(r_str.replace('D', 'E').replace('d', 'e'))
                i_val = float(i_str.replace('D', 'E').replace('d', 'e'))
                normalized.append(f"({r_val:.15g},{i_val:.15g})")
                continue
            except ValueError:
                pass
        if re.match(r'^[+\-]?(\d+\.?\d*|\d*\.?\d+)([EDed][+\-]?\d+)?\.*$', tok):
            try:
                val = float(tok.replace('D', 'E').replace('d', 'e'))
                normalized.append(f"{val:.15g}")
            except ValueError:
                normalized.append(tok)
        else:
            normalized.append(tok)
    return ' '.join(normalized)

def compare(fort: str, cpp: str) -> bool:
    fl = [normalize_line(ln) for ln in fort.splitlines() if ln.strip()]
    cl = [normalize_line(ln) for ln in cpp.splitlines() if ln.strip()]
    return fl == cl

def main():
    p = argparse.ArgumentParser(description="DeepF2C diff runner")
    p.add_argument("--fortran", required=True)
    p.add_argument("--cpp", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--int8", action="store_true")
    p.add_argument("--real8", action="store_true")
    args = p.parse_args()

    # Run Fortran
    ok_f, out_f = run_exe(args.fortran)
    if not ok_f:
        print(f"[DIFF] {args.name}: Fortran runtime error: {out_f[:80]}")
        sys.exit(1)

    # Run C++
    ok_c, out_c = run_exe(args.cpp)
    if not ok_c:
        print(f"[DIFF] {args.name}: C++ runtime error: {out_c[:80]}")
        sys.exit(1)

    if compare(out_f, out_c):
        print(f"[DIFF] {args.name}: PASS")
        sys.exit(0)
    else:
        print(f"[DIFF] {args.name}: MISMATCH")
        fl = out_f.strip().splitlines() if out_f.strip() else ["(empty)"]
        cl = out_c.strip().splitlines() if out_c.strip() else ["(empty)"]
        max_lines = max(len(fl), len(cl))
        print(f"  {'Fortran'.ljust(30)} │ {'C++'}")
        print(f"  {'-' * 65}")
        for li in range(max_lines):
            fli = fl[li].rstrip() if li < len(fl) else ""
            cli = cl[li].rstrip() if li < len(cl) else ""
            if fli == cli:
                print(f"  {fli.ljust(30)} │ {cli}")
            else:
                print(f"  ✗ {fli.ljust(28)} │ ✗ {cli}")
        print(f"  {'-' * 65}")
        sys.exit(1)

if __name__ == "__main__":
    main()
