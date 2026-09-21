#!/usr/bin/env python3
"""
LAPACK Benchmark — deepf2c benchmark corpus
===========================================
Runs the Reference-LAPACK verification suite through a built LAPACK tree and
reports PASS/FAIL with per-precision counts, in the same `PASS: N, FAIL: M,
TOTAL: T` shape the MYSTRAN / NASTRAN-95 harnesses print so the EDD loop reads
all three corpora identically.

Why this corpus's "hard metric" looks different from the other two
------------------------------------------------------------------
MYSTRAN and NASTRAN-95 are *golden-file* corpora: a run produces a `.F06` /
`.out`, and a deck passes when the text matches a stored reference within a
numeric tolerance.  LAPACK is **self-verifying**: each test driver computes its
own residuals, compares them against a threshold, and prints the verdict
(`SGEMV COMPUTATIONAL TESTS: 3456 RUN, 0 FAILED`, `... PASSED THE TESTS OF
ERROR-EXITS`, `FAILED ON CALL NUMBER: ...`).  There is no golden file to drift,
and the metric is finer-grained: one run reports millions of individual
numerical checks with an exact error count.

So the harness delegates execution to the tree's own CTest registration (one
test per `<driver>_<input>.in`), then parses the aggregated
`nb test run / numerical error / other error` table that the suite's own
`lapack_testing.py` produces.  A corpus run is PASS iff CTest reports zero
failures *and* the aggregate table reports zero numerical and zero other errors
— i.e. the two independent authorities agree.

Measured on the pure-Fortran reference build (LAPACK 3.12, gfortran 13.3,
release): 215/215 CTest tests pass in ~15s, 5,444,421 LAPACK checks and 315,872
BLAS checks, 0 numerical / 0 other errors.

Usage:
    # full suite against a built tree
    python3 benchmark_lapack.py -b build_lapack

    # a subset — ctest -R takes a REGEX, not a glob
    python3 benchmark_lapack.py -b build_lapack --test 'xeigtstd'

    # JSON for the EDD loop
    python3 benchmark_lapack.py -b build_lapack --json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
DEFAULT_BUILD_DIR = PROJECT_ROOT / "build_lapack"

# The ctest worker count, PINNED.  This number is part of the measurement, not
# a convenience knob: the suite's wall time is compared against the recorded
# pure-Fortran reference, and a run at a different width measures a different
# machine shape (the suite is CPU-bound and its drivers contend).  Recording a
# baseline at one width and comparing against a run at another silently
# invalidates the ratio — the exact failure mode `--repeat`/median reporting
# exists to avoid.
#
# So the default is a constant rather than "however many cores this box has",
# `--jobs` stays available for deliberate experiments, and the value actually
# used is PRINTED with every result so a persisted baseline says which width it
# was measured at and any drift is visible rather than assumed away.
CTEST_JOBS = 8

# Per-test timeout, derived from the recorded pure-Fortran reference rather
# than guessed.  Measured at CTEST_JOBS workers on the reference build: the
# whole 215-test suite takes ~14.7s wall (median of 5 runs), and the SLOWEST
# single test is `cnep` at ~11.0s.  A hang guard only has to be far enough
# above "legitimately slow" that it never fires on a real run, while staying
# near enough that a hang surfaces promptly — the alternative that was here
# (1800s = plain "half an hour") let ONE hung test hold a worker slot for the
# full half hour and stretched the gate by minutes for no diagnostic gain.
#
# 60s is ~5.5x the slowest reference test and ~4x the whole-suite wall: a
# generous margin for a loaded machine (ctest counts wall, and the suite is
# CPU-bound), yet a hang is caught in a minute.  Matching the per-test bound
# to the process-level one makes the process bound the real cap, so the hang
# is reported as a timeout rather than as a killed suite.
PER_TEST_TIMEOUT = 60

# "  REAL                       1630755          0   (0.00%)          0   (0.00%)"
# "  --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)"
# The `--> ` prefix is optional because both spellings occur: per-precision
# rows have none, the section total carries it.
#: ctest -V prefixes each output line of a test with ``<test-number>: ``.
_RE_CTEST_PREFIX = re.compile(r'^\s*\d+:\s?')

_RE_SUMMARY_ROW = re.compile(
    r"^\s*(?:-->\s*)?"
    r"(REAL|DOUBLE PRECISION|COMPLEX16|COMPLEX|ALL PRECISIONS|ALL PRECISION)"
    r"\s+(\d+)\s+(\d+)\s+\(\s*[\d.]+%\)\s+(\d+)\s+\(\s*[\d.]+%\)\s*$")
# "100% tests passed, 0 tests failed out of 215"
_RE_CTEST_TOTAL = re.compile(
    r"(\d+(?:\.\d+)?)%\s+tests passed,\s+(\d+)\s+tests failed out of\s+(\d+)")
# A section heading that tells LAPACK checks from BLAS checks.
_RE_SECTION = re.compile(r"^-+\s*(LAPACK|BLAS)\b.*$")
# Each driver's own closing line: " Total time used =         1.59 seconds".
# This is the driver's CPU time, self-reported — the piece the corpus-wide
# total is summed from (see _sum_driver_cpu).
_RE_DRIVER_TIME = re.compile(r"Total time used =\s*([0-9.]+)\s*seconds")


def _sum_driver_cpu(build_dir: Path) -> tuple[float, int]:
    """``(total CPU seconds, drivers counted)`` across the suite's driver logs.

    Every driver ends by reporting its own ``Total time used = N seconds``.
    Summed over the run, that is this corpus's load-immune compute aggregate —
    the LAPACK analogue of the other corpora's ``Benchmark Total CPU time``
    (ctest's own wall time, by contrast, moves with machine load).

    Only a driver that RAN TO COMPLETION has the line, so a run that hangs or
    dies part-way sums to less than a clean one.  The caller therefore reports
    this only alongside the suite's verdict, and the EDD loop records it only
    for a clean run — a partial total must never be read as a fast run.
    """
    total = 0.0
    seen = 0
    for out in sorted((build_dir / "TESTING").glob("*.out")):
        try:
            text = out.read_text(errors="replace")
        except OSError:
            continue
        found = _RE_DRIVER_TIME.search(text)
        if found:
            total += float(found.group(1))
            seen += 1
    return round(total, 2), seen


def _counts() -> dict:
    return {"run": 0, "numerr": 0, "otherr": 0}


def parse_summary(text: str) -> tuple[dict, dict]:
    """Parse the suite's own aggregate table into ``(lapack, blas)`` totals.

    The table is printed per section (`----- LAPACK: ... -----` then
    `----- BLAS: ... -----`), each with per-precision rows and an
    `--> ALL PRECISIONS` total.  Only the totals are summed here — summing the
    per-precision rows as well would double-count.
    """
    lapack, blas = _counts(), _counts()
    section = None
    for line in text.splitlines():
        # ctest -V prefixes every line of a test's output with `<n>: `, so a
        # pattern anchored at the line start matches nothing and every count
        # reads 0 — a verdict with no checks behind it.  The prefix is
        # ctest's, not the suite's, and it is stripped here.
        line = _RE_CTEST_PREFIX.sub('', line)
        m = _RE_SECTION.match(line.strip())
        if m:
            section = m.group(1).lower()
            continue
        row = _RE_SUMMARY_ROW.match(line)
        if row and "ALL PRECISION" in row.group(1):
            bucket = lapack if section == "lapack" else blas if section == "blas" else None
            if bucket is not None:
                bucket["run"] += int(row.group(2))
                bucket["numerr"] += int(row.group(3))
                bucket["otherr"] += int(row.group(4))
    return lapack, blas


def parse_ctest(text: str) -> tuple[int, int]:
    """``(passed, failed)`` from CTest's own final line."""
    m = _RE_CTEST_TOTAL.search(text)
    if not m:
        return 0, 0
    return int(m.group(3)) - int(m.group(2)), int(m.group(2))


def _ok_from(lap: dict, blas: dict, passed: int, failed: int) -> bool:
    """The corpus verdict — two independent authorities must agree.

    CTest counts *tests* (whole drivers on whole inputs); the summary table
    counts individual *numerical checks* inside them.  A run is green only when
    both are: CTest catches a driver that crashed or produced no output at all
    (which the table cannot see, since it only tallies what was printed), and
    the table catches a driver that ran to completion while reporting failing
    checks (which CTest does not inspect).
    """
    return (
        failed == 0
        and passed > 0
        # The table must actually have been READ.  Without this a run whose
        # output never reached the parser is green on every count it could
        # not see — a verdict with no checks behind it, which is the one
        # shape a self-verifying corpus must never accept.
        and lap["run"] > 0 and blas["run"] > 0
        and lap["numerr"] == 0 and lap["otherr"] == 0
        and blas["numerr"] == 0 and blas["otherr"] == 0
    )


def run_suite(build_dir: Path, jobs: int, test_pattern: str | None,
              timeout: int, verbose: bool) -> tuple[dict, str]:
    """Run ctest in *build_dir*; return ``(result_dict, raw_output)``."""
    # `-V`, not `--output-on-failure`.  The suite's verdict is its OWN
    # aggregate table, which the SUMMARY test prints to stdout — and
    # `--output-on-failure` forwards a test's output only when it FAILED, so
    # on a green run the table never reaches this parser and every count
    # reads 0.  Measured: 215/215 passed with `lapack_run: 0`, i.e. a verdict
    # with no checks behind it.
    cmd = ["ctest", "-j", str(jobs), "-V", "--timeout", str(timeout)]
    if test_pattern:
        cmd += ["-R", test_pattern]
    started = time.monotonic()
    proc = subprocess.run(cmd, cwd=build_dir, capture_output=True, text=True)
    elapsed = time.monotonic() - started
    out = proc.stdout + proc.stderr

    passed, failed = parse_ctest(out)
    lap, blas = parse_summary(out)

    driver_cpu, drivers = _sum_driver_cpu(build_dir)

    result = {
        "jobs": jobs,
        "timeout_s": timeout,
        "ctest_passed": passed,
        "ctest_failed": failed,
        "lapack_run": lap["run"],
        "lapack_numerr": lap["numerr"],
        "lapack_otherr": lap["otherr"],
        "blas_run": blas["run"],
        "blas_numerr": blas["numerr"],
        "blas_otherr": blas["otherr"],
        "elapsed_s": round(elapsed, 2),
        "driver_cpu_s": driver_cpu,
        "drivers_timed": drivers,
    }
    result["ok"] = _ok_from(lap, blas, passed, failed)
    return result, out


def _selftest() -> bool:
    """Verify the parser against a real captured summary (no build needed)."""
    sample = (
        " ----------------- LAPACK: Default API and Extended API (_64) ----------------- \n"
        "  SUMMARY                nb test run      numerical error          other error\n"
        "  ==================   =============   ==================   ==================\n"
        "  REAL                       1630755          0   (0.00%)          0   (0.00%)\n"
        "  DOUBLE PRECISION           1631577          0   (0.00%)          0   (0.00%)\n"
        "  COMPLEX                    1090511          0   (0.00%)          0   (0.00%)\n"
        "  COMPLEX16                  1091578          0   (0.00%)          0   (0.00%)\n"
        "  --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)\n"
        " ------------------ BLAS: Default API and Extended API (_64) ------------------ \n"
        "  --> ALL PRECISIONS          315872          0   (0.00%)          0   (0.00%)\n"
        "100% tests passed, 0 tests failed out of 215\n"
    )
    lap, blas = parse_summary(sample)
    p, f = parse_ctest(sample)
    checks = [
        ("lapack run", lap["run"], 5444421),
        ("blas run", blas["run"], 315872),
        ("ctest passed", p, 215),
        ("ctest failed", f, 0),
    ]
    ok = True
    for name, got, want in checks:
        if got != want:
            print(f"  SELFTEST FAIL: {name} = {got}, expected {want}")
            ok = False
    # A failing summary must NOT parse as ok.  Patch the LAPACK section total
    # specifically: a blind string replace on the error columns would also hit
    # the BLAS section (and every per-precision row), so it could not tell
    # which authority actually noticed the injected error.
    bad = sample.replace(
        "  --> ALL PRECISIONS         5444421          0   (0.00%)          0   (0.00%)",
        "  --> ALL PRECISIONS         5444421          7   (0.00%)          0   (0.00%)")
    if bad == sample:
        print("  SELFTEST FAIL: negative fixture did not apply "
              "(summary wording drifted)")
        return False
    lap_bad, blas_bad = parse_summary(bad)
    if lap_bad["numerr"] != 7:
        print(f"  SELFTEST FAIL: injected numerical error parsed as "
              f"{lap_bad['numerr']}, expected 7")
        ok = False
    if blas_bad["numerr"] != 0:
        print("  SELFTEST FAIL: injecting an error into LAPACK changed BLAS")
        ok = False
    # And the run must be rejected end-to-end, not just parsed.
    if _ok_from(lap_bad, blas_bad, p, f):
        print("  SELFTEST FAIL: a summary with 7 numerical errors passed the gate")
        ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the LAPACK verification suite")
    # `-x` is the shared corpus-suite handle (see edd/bench_hooks.py): the EDD
    # harness passes the RUN TARGET there for every corpus.  For a
    # single-executable corpus that is the binary; this suite runs in a built
    # tree, so it is accepted as the build dir — same flag, corpus's own
    # meaning, no special case in the harness.
    ap.add_argument("-x", "--exe", dest="run_target", nargs="?", default=None,
                    help=argparse.SUPPRESS)
    ap.add_argument("-b", "--build-dir", type=Path, default=DEFAULT_BUILD_DIR)
    ap.add_argument("-j", "--jobs", type=int, default=CTEST_JOBS,
                    help=f"ctest workers (PINNED at {CTEST_JOBS}: the reference "
                         f"baseline was measured there, so a different width is "
                         f"a different measurement — override only to experiment)")
    ap.add_argument("--test", type=str, default=None,
                    help="ctest -R REGEX (ctest uses regex, not glob: "
                         "'xeigtstd' matches, '.*eigtstd.*' too, but "
                         "'*eigtstd*' matches nothing)")
    ap.add_argument("--timeout", type=int, default=PER_TEST_TIMEOUT,
                    help=f"per-test timeout in seconds (default "
                         f"{PER_TEST_TIMEOUT}s — ~5.5x the slowest reference "
                         f"test at -j {CTEST_JOBS}; see PER_TEST_TIMEOUT)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    # A run target wins over the default build dir; -b still wins over both.
    if args.run_target and args.build_dir == DEFAULT_BUILD_DIR:
        args.build_dir = Path(args.run_target)

    if args.selftest:
        ok = _selftest()
        print("selftest:", "PASS" if ok else "FAIL")
        return 0 if ok else 1

    # WHERE the registrations are depends on how the tree was configured, and
    # the two arrangements in use are both legitimate:
    #
    #   in-source      — the project's own build (and the reference tree)
    #                    configures in place, so CTestTestfile.cmake is in the
    #                    tree root;
    #   out-of-source  — the generated build runs `cmake -S <tree> -B
    #                    <tree>/build`, so the registrations are one level
    #                    down.
    #
    # Looking only at the root found the generated tree unregistered and told
    # the operator to "build first" a tree that was already built — the
    # build had succeeded, 7045/7045 objects linked, and the message named
    # the wrong problem.
    root = args.build_dir
    if not (root / "CTestTestfile.cmake").exists() \
            and (root / "build" / "CTestTestfile.cmake").exists():
        root = root / "build"
    if not (root / "CTestTestfile.cmake").exists():
        print(f"no CTest registration in {args.build_dir} or "
              f"{args.build_dir}/build — build first with "
              f"scripts_v2/edd/generic_builder.py --config f2c_lapack.json "
              f"-b {args.build_dir}")
        return 2

    result, out = run_suite(root, args.jobs, args.test,
                            args.timeout, args.verbose)

    if args.json:
        print(json.dumps(result, indent=1))
    else:
        if args.verbose:
            print(out)
        print(f"LAPACK checks: {result['lapack_run']} run, "
              f"{result['lapack_numerr']} numerical error, "
              f"{result['lapack_otherr']} other error")
        print(f"BLAS   checks: {result['blas_run']} run, "
              f"{result['blas_numerr']} numerical error, "
              f"{result['blas_otherr']} other error")
        print(f"ctest: {result['ctest_passed']} passed, "
              f"{result['ctest_failed']} failed")
        # The corpus-wide compute aggregate, in the spelling the EDD harness's
        # default `bench_parse_cpu` recognises — so LAPACK reports a total the
        # same way MYSTRAN / NASTRAN-95 do, instead of falling back to wall
        # time.  The driver COUNT goes on its own line: the harness parses the
        # value by splitting on ':', so anything trailing it would break the
        # float conversion (and silently cost us the CPU total).
        print(f"drivers timed: {result['drivers_timed']}")
        print(f"ctest jobs: {result['jobs']}   per-test timeout: "
              f"{result['timeout_s']}s")
        # The corpus-wide compute aggregate, in the spelling the EDD harness's
        # default `bench_parse_cpu` recognises — so LAPACK reports a total the
        # same way MYSTRAN / NASTRAN-95 do, instead of falling back to wall
        # time.  The width goes on its own line above: the harness parses the
        # value by splitting on ':', so anything trailing it would break the
        # float conversion (and silently cost us the CPU total).
        print(f"Benchmark Total CPU time: {result['driver_cpu_s']}s")
        print(f"elapsed: {result['elapsed_s']}s")

    total = result["ctest_passed"] + result["ctest_failed"]
    if not result["ok"]:
        # State WHY.  A bare "PASS: 0, FAIL: 0, TOTAL: 0" is indistinguishable
        # from a clean run of an empty selection, and a graded corpus must not
        # be able to fail silently.
        reasons = []
        if result["ctest_failed"]:
            reasons.append(f"{result['ctest_failed']} ctest test(s) failed")
        if result["ctest_passed"] == 0:
            reasons.append("no tests ran (check --test pattern / build)")
        if result["lapack_numerr"]:
            reasons.append(f"{result['lapack_numerr']} LAPACK numerical error(s)")
        if result["lapack_otherr"]:
            reasons.append(f"{result['lapack_otherr']} LAPACK other error(s)")
        if result["blas_numerr"]:
            reasons.append(f"{result['blas_numerr']} BLAS numerical error(s)")
        if result["blas_otherr"]:
            reasons.append(f"{result['blas_otherr']} BLAS other error(s)")
        print("BENCHMARK FAILED: " + "; ".join(reasons or ["unknown"]))
        print(f"PASS: {result['ctest_passed']}, FAIL: {result['ctest_failed']}, "
              f"TOTAL: {total}")
        return 1
    print(f"PASS: {result['ctest_passed']}, FAIL: 0, TOTAL: {total}")
    return 0


# ── EDD benchmark hooks ───────────────────────────────────────
# This corpus is SELF-VERIFYING, which changes three of the four hook slots.
# Each driver computes its own residuals and prints a verdict, so there is no
# golden file to store and nothing for a `--baseline` to point at; and the run
# target is the built tree (the suite drives its own CTest registrations), not
# a single executable.
#
# These lived in `lapack-build/scripts/build_lapack.py` until the three
# per-corpus builders were deleted.  They were never builder code — a hook
# receives a BenchEnv the harness assembles and reads only its fields — so
# they belong here, in the corpus's benchmark script, which is the module
# `edd/bench_hooks.py` reads.  Losing them was silent: the harness fell back
# to its convention default and invoked this script with `--baseline` and
# `-k`, which it does not accept, so TEST 5 died at argument parsing with the
# BUILD already green (measured: 7045/7045 objects linked, then
# `benchmark_lapack.py: error: unrecognized arguments: --baseline ... -k`).

#: Marker: the reference (pure-Fortran) build ran green.
ORIGIN_STAMP = "self_verifying.origin"
#: The recorded reference measurement, beside the marker.
REFERENCE_JSON = "reference.json"
#: How many times the reference suite is timed before its median is recorded.
#: A single wall time on a loaded machine is not a baseline; MYSTRAN's
#: timebench records a median for the same reason.  Measured spread over 5
#: reference runs: 14.60 / 14.63 / 14.66 / 14.66 / 14.69s.
REFERENCE_RUNS = 5


def bench_argv(env):
    """The suite runs in a built tree, not on one executable.

    `-x` receives that tree; the suite discovers its own registrations.  No
    `--baseline`: there is no golden to compare against — each driver already
    checks itself, so the flag would be meaningless rather than ignored.

    Deliberately does NOT forward `env.timeout` as `--timeout`: they are two
    different bounds, and conflating them was a real defect.  `env.timeout` is
    the harness's bound on the whole benchmark PROCESS, while this script's
    `--timeout` is CTest's PER-TEST bound, derived here from the measured
    reference.  Passing the process bound through made the per-test bound
    1800s, so one hung driver cost its ctest slot for half an hour.  Measured
    on a tree with 2 hung drivers: ~30min before, 277s after.
    """
    target = env.build_dir if env.build_dir is not None else env.exe
    return ["-x", str(target)]


def bench_origin_ready(env):
    """The origin here is a recorded green reference run, not stored output."""
    return (env.origin_dir / ORIGIN_STAMP).is_file()


def bench_save_origin(env):
    """Record that the pure-Fortran reference build ran green.

    There is no golden to copy: the suite's own verdict IS the reference.  A
    run that did NOT come back green must record nothing — returning a count
    for a failed run would hand the EDD loop an origin that silently misjudges
    every later batch.
    """
    if not env.ok:
        return 0
    env.origin_dir.mkdir(parents=True, exist_ok=True)
    (env.origin_dir / ORIGIN_STAMP).write_text(
        "reference (pure-Fortran) build reported a clean run\n")
    _record_reference_median(env)
    return 1


def _record_reference_median(env) -> None:
    """Time the reference suite REFERENCE_RUNS times; persist the median.

    The stamp above answers "did the reference run green?" — this answers "how
    long does it take?", which a later C++ run needs in order to say anything
    about speed.

    Diagnostics only: any failure leaves the stamp (which is what makes the
    origin usable) in place.  Never raises — an unusable reference TIMING must
    not cost us a usable reference RUN.
    """
    runs, cpu_runs, meta = [], [], {}
    for _ in range(REFERENCE_RUNS):
        try:
            proc = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "-x",
                 str(env.build_dir), "--json"],
                capture_output=True, text=True, timeout=env.timeout,
                cwd=str(PROJECT_ROOT))
        except (subprocess.TimeoutExpired, OSError):
            continue
        try:
            # --json prints the result object, but the PASS/FAIL summary line
            # follows it on stdout.  Take the FIRST complete JSON value rather
            # than assuming the object runs to EOF — a trailing line made
            # json.loads reject the whole payload (silently, as a skipped run).
            start = proc.stdout.index("{")
            payload, _ = json.JSONDecoder().raw_decode(proc.stdout[start:])
        except (ValueError, json.JSONDecodeError):
            continue
        if not payload.get("ok"):
            continue
        runs.append(float(payload["elapsed_s"]))
        cpu_runs.append(float(payload.get("driver_cpu_s") or 0.0))
        meta = {k: payload.get(k) for k in
                ("jobs", "timeout_s", "ctest_passed", "lapack_run",
                 "lapack_numerr", "lapack_otherr", "blas_run",
                 "blas_numerr", "blas_otherr")}
    if not runs:
        return

    def _median(xs):
        xs = sorted(xs)
        n = len(xs)
        return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0

    record = {
        "check": str(env.build_dir),
        "runs": len(runs),
        "wall_runs_s": runs,
        "wall_median_s": round(_median(runs), 2),
        "driver_cpu_median_s": round(_median(cpu_runs), 2),
        **{k: v for k, v in meta.items() if v is not None},
    }
    try:
        (env.origin_dir / REFERENCE_JSON).write_text(
            json.dumps(record, indent=2) + "\n")
    except OSError:
        pass


if __name__ == "__main__":
    sys.exit(main())
