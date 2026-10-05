#!/usr/bin/env python3
"""
check_determinism.py — Verify alforce generates byte-identical output under
different PYTHONHASHSEED values (Iron Rule 10).

Python's ``PYTHONHASHSEED`` randomizes iteration order of ``dict`` and ``set``.
If the emitter/package path relies on dict/set iteration order, two runs with
different seeds can produce different C++ bytes, breaking incremental builds
and EDD DIFF comparisons.  This script runs the pipeline under 3 seeds and
byte-compares the generated output.

Usage:
  python3 scripts_v2/util/check_determinism.py --config <project.json> [--out-dir DIR] [--jobs N]
  python3 scripts_v2/util/check_determinism.py --single path/to/file.f [--out-dir DIR]
  python3 scripts_v2/util/check_determinism.py --target-dir <dir>   # already-built output: just re-run

Exit code 0 = deterministic; 1 = differences found; 2 = error.
"""

import argparse
import filecmp
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUN_PIPELINE = PROJECT_ROOT / "scripts_v2" / "run_pipeline.py"
SEEDS = (0, 1, 2)


def run_pipeline(args: list, seed: int, out_dir: Path) -> bool:
    """Run the pipeline once under the given hash seed. Returns True on success."""
    env = os.environ.copy()
    env["PYTHONHASHSEED"] = str(seed)
    cmd = [sys.executable, str(RUN_PIPELINE), *args, "--output-dir", str(out_dir)]
    result = subprocess.run(cmd, cwd=PROJECT_ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    if result.returncode != 0:
        print(f"[seed={seed}] pipeline FAILED (rc={result.returncode}):", file=sys.stderr)
        print(result.stdout[-2000:], file=sys.stderr)
        return False
    return True


# Runtime-report fields that legitimately differ between runs and are NOT
# part of the emitted C++ (they carry wall-clock / environment info).
_REPORT_NOISE_FIELDS = ("timestamp",)


def normalize_report(text: bytes) -> bytes:
    """Strip volatile metadata fields (e.g. timestamp) from report JSON.

    Reports are diagnostics, not emitted C++; a wall-clock timestamp must
    not be flagged as a determinism violation.
    """
    try:
        import json
        data = json.loads(text.decode("utf-8"))
    except Exception:
        return text
    if not isinstance(data, dict):
        return text
    changed = False
    for field in _REPORT_NOISE_FIELDS:
        if field in data:
            del data[field]
            changed = True
    if not changed:
        return text
    return json.dumps(data, sort_keys=True).encode("utf-8")


def collect_files(root: Path) -> list:
    """Return all regular files under root (excluding __pycache__), sorted."""
    if not root.exists():
        return []
    files = [p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    return sorted(str(p.relative_to(root)) for p in files)


def _same_content(pa: Path, pb: Path) -> bool:
    """Byte-compare two files, normalizing volatile report metadata."""
    try:
        with pa.open("rb") as fa, pb.open("rb") as fb:
            a, b = fa.read(), fb.read()
    except OSError:
        return False
    if pa.name == "f2c_report.json" and pb.name == "f2c_report.json":
        return normalize_report(a) == normalize_report(b)
    return a == b


def compare_dirs(a: Path, b: Path) -> list:
    """Return list of relative-path differences between two output dirs."""
    files_a = collect_files(a)
    files_b = collect_files(b)
    diffs = []
    for rel in sorted(set(files_a) | set(files_b)):
        pa, pb = a / rel, b / rel
        if not pa.exists() or not pb.exists():
            diffs.append(f"{rel}: exists in one but not the other")
            continue
        if not _same_content(pa, pb):
            diffs.append(f"{rel}: byte-different")
    return diffs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", "-c", help="Project JSON config passed to run_pipeline.py")
    parser.add_argument("--single", help="Single-file mode: path to a .f file")
    parser.add_argument("--target-dir", help="Source tree to convert (dir or glob); overrides --config/--single")
    parser.add_argument("--out-dir", default=None, help="Temporary base for outputs (default: system temp)")
    parser.add_argument("--keep-temps", action="store_true", help="Keep output dirs on failure/diff")
    parser.add_argument("--jobs", "-j", type=int, default=1, help="Parallel pipeline jobs")
    args = parser.parse_args()

    if not args.config and not args.single and not args.target_dir:
        parser.error("One of --config / --single / --target-dir is required")

    base_out = Path(args.out_dir) if args.out_dir else Path(tempfile.mkdtemp(prefix="f2c_det_"))
    base_out.mkdir(parents=True, exist_ok=True)

    pipeline_args: list = []
    if args.config:
        pipeline_args = ["--config", args.config, "--force"]
    elif args.single:
        pipeline_args = ["--single", args.single, "--force"]
    else:
        pipeline_args = [args.target_dir, "--force"]
    if args.jobs > 1:
        pipeline_args += ["--jobs", str(args.jobs)]

    out_dirs = {}
    ok = True
    for seed in SEEDS:
        out = base_out / f"out_{seed}"
        if out.exists():
            shutil.rmtree(out)
        if not run_pipeline(pipeline_args, seed, out):
            ok = False
            break
        out_dirs[seed] = out

    if not ok:
        print("FAIL: pipeline errored under one or more seeds", file=sys.stderr)
        return 2

    print(f"Generated output for seeds {SEEDS} in {base_out}")
    diffs = []
    for seed in SEEDS[1:]:
        diffs += [f"[{SEEDS[0]} vs {seed}] {d}" for d in compare_dirs(out_dirs[SEEDS[0]], out_dirs[seed])]

    if diffs:
        print(f"FAIL: {len(diffs)} byte-differences across hash seeds:")
        for d in diffs:
            print(f"  {d}")
        if not args.keep_temps:
            shutil.rmtree(base_out)
        return 1

    print(f"PASS: output identical across seeds {SEEDS} ({len(collect_files(out_dirs[SEEDS[0]]))} files)")
    if not args.keep_temps:
        shutil.rmtree(base_out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
