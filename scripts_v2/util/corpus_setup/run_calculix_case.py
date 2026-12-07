#!/usr/bin/env python3
"""Run one CalculiX test deck in a scratch directory and compare against .dat.ref."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 4:
        print(f"usage: {sys.argv[0]} <calculix_bin> <test_dir> <case_stem>", file=sys.stderr)
        return 2
    ccx_bin, test_dir_s, stem = sys.argv[1], sys.argv[2], sys.argv[3]
    test_dir = Path(test_dir_s)
    inp = test_dir / f"{stem}.inp"
    ref = test_dir / f"{stem}.dat.ref"
    datcheck = test_dir / "datcheck.pl"
    if not inp.is_file() or not ref.is_file():
        print(f"missing {inp} or {ref}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        shutil.copy2(inp, tdp / inp.name)
        shutil.copy2(ref, tdp / ref.name)
        env = dict(os.environ, OMP_NUM_THREADS="1")
        proc = subprocess.run([ccx_bin, stem], cwd=td, env=env, capture_output=True, text=True)
        dat = tdp / f"{stem}.dat"
        if proc.returncode != 0 or not dat.is_file():
            print(proc.stdout[-1000:])
            print(proc.stderr[-1000:], file=sys.stderr)
            return proc.returncode or 1
        dat_text = dat.read_text(errors="replace")
        ref_text = ref.read_text(errors="replace")
        if len(dat_text.splitlines()) != len(ref_text.splitlines()):
            print(f"{stem}: line count mismatch ({len(dat_text.splitlines())} vs {len(ref_text.splitlines())})", file=sys.stderr)
            return 1
        if "NaN" in dat_text:
            print(f"{stem}: NaN in output", file=sys.stderr)
            return 1
        dc = subprocess.run(["perl", str(datcheck), stem], cwd=td, capture_output=True, text=True)
        if dc.returncode != 0 or dc.stdout.strip():
            print(dc.stdout, file=sys.stderr)
            print(dc.stderr, file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
