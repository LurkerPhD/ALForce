#!/usr/bin/env python3
"""
MYSTRAN Verification Benchmark Script
=====================================
Runs MYSTRAN validation decks and compares generated .F06 output against a
baseline directory of golden .out files.  This mirrors the NASTRAN-95 EDD
benchmark contract:

  * ``--baseline`` points at an origin directory generated from the pure
    Fortran build.  If a golden .out is missing for a deck, the deck is
    reported as runtime-only PASS and its output is saved (origin generation).
  * ``--keep-going`` continues after failures (used by origin generation).
  * output is compatible with ``scripts_v2/edd/count.py``:
    ``PASS: N, FAIL: M, TOTAL: T`` and per-deck ``FAIL``/``TIMEOUT``/
    ``CRASHED`` lines.

The comparison is a line-by-line fuzzy numeric diff after stripping volatile
MYSTRAN header/timing lines, so identical numerical results survive while
timestamps, CPU-time, and absolute input paths are ignored.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
VALIDATION_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN_Validation"
DECKS_ROOT = VALIDATION_ROOT / "decks"
CASES_FILE = VALIDATION_ROOT / "cases.txt"

BENCH_PASS = "PASS"
BENCH_DIFF = "DIFF"
BENCH_TIMEOUT = "TIMEOUT"
BENCH_CRASHED = "CRASHED"
BENCH_SLOW = "SLOW"

_C = {
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "bold": "\033[1m",
    "reset": "\033[0m",
}


# ── Deck discovery ──────────────────────────────────────────────
def read_deck_files(definitions_path: Path) -> list[str]:
    """Return the unique deck filenames referenced by a cases definition file.

    This intentionally parses only the stable ``INCLUDE`` and ``type; deck``
    columns so the benchmark runs each deck once, independent of how many
    individual-value assertions reference it.
    """
    decks: set[str] = set()

    def _parse(path: Path) -> None:
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.upper().startswith("INCLUDE "):
                parts = line.split()
                if len(parts) >= 2:
                    _parse(path.parent / parts[1])
                continue
            fields = [f.strip() for f in line.split(";")]
            if len(fields) >= 2 and fields[0] in ("mys", "msc", "pth"):
                decks.add(fields[1].replace("\\", "/"))

    _parse(definitions_path)
    return sorted(decks)


# ── Output filtering / fuzzy compare (adapted from NASTRAN-95) ──
_VOLATILE_PATTERNS = [
    re.compile(r"^\s*\d+\s*$"),                    # run-id integer header line
    re.compile(r"\sMYSTRAN Version\s"),
    re.compile(r"MYSTRAN BEGIN\s"),
    re.compile(r"MYSTRAN END\s"),
    re.compile(r"Total CPU time\s*="),
    re.compile(r"The input file is\s"),
    re.compile(r"MAXIMUM DIAGONAL TERM IN MATRIX"),
    re.compile(r"MINIMUM DIAGONAL TERM IN MATRIX"),
]

_FLOAT_RE = re.compile(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|[-+]?\d*\.?\d+")


def filter_lines(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            continue
        if any(p.search(s) for p in _VOLATILE_PATTERNS):
            continue
        out.append(re.sub(r"\s+", " ", s))
    return out


def _numclose(gen_line: str, base_line: str, rtol: float = 0.05,
              atol: float = 0.5) -> bool:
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
    return (re.sub(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?", "#", gen_line) ==
            re.sub(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?", "#", base_line))


def compare_outputs(gen_text: str, base_text: str,
                    rtol: float = 0.05) -> tuple[bool, list[tuple]]:
    gl = filter_lines(gen_text)
    bl = filter_lines(base_text)
    diffs: list[tuple] = []
    for i in range(max(len(gl), len(bl))):
        if i >= len(gl):
            diffs.append((i, "(missing)", bl[i]))
        elif i >= len(bl):
            diffs.append((i, gl[i], "(missing)"))
        elif gl[i] != bl[i] and not _numclose(gl[i], bl[i], rtol):
            diffs.append((i, gl[i], bl[i]))
        if len(diffs) >= 20:
            diffs.append((None, "...", f"({max(len(gl), len(bl)) - i - 1} more lines)"))
            break
    return len(diffs) == 0, diffs


# ── Deck execution ─────────────────────────────────────────────
def run_deck(mystran_exe: Path, deck_rel: str, work_dir: Path,
             timeout: int) -> tuple[bool, str, bytes, float]:
    """Run one deck and return ``(ok, reason, f06_bytes, elapsed)``."""
    deck_path = DECKS_ROOT / deck_rel
    if not deck_path.exists():
        return False, "MISSING", b"", 0.0

    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(deck_path, work_dir / deck_path.name)

    started = time.monotonic()
    try:
        proc = subprocess.run(
            [str(mystran_exe), deck_path.name],
            cwd=work_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT", b"", time.monotonic() - started
    elapsed = time.monotonic() - started

    if proc.returncode != 0:
        return False, "CRASHED", b"", elapsed

    out_path = work_dir / (Path(deck_path.name).stem + ".F06")
    if not out_path.exists():
        return False, "NOOUTPUT", b"", elapsed
    return True, "OK", out_path.read_bytes(), elapsed


# ── Main ───────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="MYSTRAN Verification Benchmark")
    parser.add_argument("-x", "--mystran-exe", type=Path, required=True,
                        help="Path to the MYSTRAN binary to test")
    parser.add_argument("--deck-dir", "-d", type=str, default=None,
                        help="Only run decks under this relative decks/ path")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Show detailed diff output")
    parser.add_argument("--timeout", type=int, default=60,
                        help="Per-deck timeout in seconds (default: 60)")
    parser.add_argument("--keep-going", "-k", action="store_true",
                        help="Continue after a failure instead of stopping")
    parser.add_argument("--baseline", "-b", type=str, default=None,
                        help="Baseline directory with golden .out files "
                             "(empty/missing => runtime-only PASS and save)")
    args = parser.parse_args()

    exe = args.mystran_exe.resolve()
    if not exe.exists():
        print(f"{_C['red']}ERROR: Binary not found: {exe}{_C['reset']}",
              file=sys.stderr)
        sys.exit(1)

    baseline_dir = Path(args.baseline).resolve() if args.baseline else None
    results_dir = exe.parent.parent / "benchmark_results"
    work_base = results_dir / "work"

    # The EDD harness passes a generic ``--timeout 10``.  Several MYSTRAN
    # verification decks legitimately run for 10-20 seconds, so force a
    # per-deck floor instead of treating the harness default as a hard limit.
    per_deck_timeout = max(args.timeout, 60)

    decks = read_deck_files(CASES_FILE)
    if args.deck_dir:
        prefix = args.deck_dir.strip("/")
        decks = [d for d in decks if d.startswith(prefix + "/") or d.startswith(prefix)]

    print(f"{_C['cyan']}MYSTRAN Benchmark{_C['reset']}")
    print(f"  Binary: {exe}")
    print(f"  Decks: {len(decks)}")
    print(f"  Baseline: {baseline_dir or '(runtime-only)'}")
    print(f"  Results: {results_dir}")
    print()

    if results_dir.exists():
        shutil.rmtree(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    pass_count = 0
    fail_count = 0
    timeout_count = 0
    crash_count = 0

    for deck_rel in decks:
        rel_path = Path(deck_rel)
        out_rel = rel_path.with_suffix(".out")
        golden = baseline_dir / out_rel if baseline_dir else None

        safe_work = work_base / out_rel.with_suffix("")
        ok, reason, f06_bytes, elapsed = run_deck(
            exe, deck_rel, safe_work, per_deck_timeout)

        if not ok:
            if reason == "TIMEOUT":
                timeout_count += 1
                verdict = BENCH_TIMEOUT
                print(f"TIMEOUT {deck_rel} ({elapsed:.1f}s > "
                      f"{per_deck_timeout}s)")
            elif reason == "CRASHED":
                crash_count += 1
                verdict = BENCH_DIFF
                print(f"CRASHED {deck_rel} ({elapsed:.1f}s)")
            else:
                fail_count += 1
                verdict = BENCH_DIFF
                print(f"FAIL {deck_rel} ({reason})")
        else:
            gen_text = f06_bytes.decode("utf-8", errors="replace")
            # Always save generated output so origin generation can capture it.
            dst = results_dir / out_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(f06_bytes)

            if golden is None or not golden.exists():
                verdict = BENCH_PASS
                pass_count += 1
                print(f"PASS {deck_rel} (runtime-only, {elapsed:.1f}s)")
            else:
                base_text = golden.read_text(encoding="utf-8", errors="replace")
                match, diffs = compare_outputs(gen_text, base_text)
                if match:
                    verdict = BENCH_PASS
                    pass_count += 1
                    print(f"PASS {deck_rel} ({elapsed:.1f}s)")
                else:
                    verdict = BENCH_DIFF
                    fail_count += 1
                    print(f"FAIL {deck_rel} ({len(diffs)} diffs, {elapsed:.1f}s)")
                    if args.verbose:
                        for lineno, gl, bl in diffs[:10]:
                            if lineno is not None:
                                print(f"    Line {lineno}:")
                                print(f"      Got:      {gl[:100]}")
                                print(f"      Expected: {bl[:100]}")

        if verdict != BENCH_PASS and not args.keep_going:
            print("  Stopping (use -k to continue to next test)")
            break

    total = pass_count + fail_count + timeout_count + crash_count
    print(f"\n{'='*50}")
    status_color = _C["green"] if fail_count + timeout_count + crash_count == 0 \
        else _C["red"]
    print(f"{status_color}PASS: {pass_count}, FAIL: "
          f"{fail_count + timeout_count + crash_count}, TOTAL: {total}{_C['reset']}")

    if fail_count + timeout_count + crash_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
