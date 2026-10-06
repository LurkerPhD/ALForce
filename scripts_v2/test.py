#!/usr/bin/env python3
"""scripts_v2/test.py — test runner v2 (subcommand CLI).

Subcommands:
  list                      list discovered tests
  run [tests...]            run tests (default: all) and save fingerprints
      --filter STR  --fc FC  -i 4|8  -j N  --mode debug|release  --cc CC
  report                    summarize saved fingerprints

Every run syncs todo_v2.yml (the old `update` subcommand is gone — its
full-suite reconcile is now the default behavior).  With no subcommand,
`run` is the default (full suite, all configs).

Exit code: any FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND → 1 (never 0 on
failure — this is the v2 contract that replaces v1's ambiguous behavior).
"""


import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from edd import runner, todo_v2  # noqa: E402
from edd import verify  # noqa: E402
from edd import progress  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from alcorpora.verify import log
from alcorpora.verify.log import Action  # noqa: E402
from alcorpora.verify.log import C  # noqa: E402

TODO_PATH = PROJECT_ROOT / 'todo_v2.yml'

BAD_STATUSES = {runner.BUILD_FAIL, runner.CONVERT_FAIL,
                runner.CPP_BUILD_FAIL, runner.FORTRAN_BUILD_FAIL,
                runner.DIFF, runner.TIMEOUT, runner.NOT_FOUND}


_TEST_LIST_SNAPSHOT = '.test_list.snapshot'  # build-dir-local test-set fingerprint


def _test_list_changed(bd: Path, tests: list[str]) -> bool:
    """True if the discovered test set differs from what built *bd*.

    A new/removed test changes the CMake GLOB inputs; without a
    CONFIGURE_DEPENDS glob the build dir must be regenerated.  The set is
    snapshotted into the build dir after each run so only genuine test-set
    changes force a purge.
    """
    snap = bd / _TEST_LIST_SNAPSHOT
    if not snap.exists():
        return True  # first run into this dir — nothing built yet
    try:
        prev = set(snap.read_text(encoding='utf-8').splitlines())
    except OSError:
        return True
    return prev != set(tests)


def purge_build_dirs(force: bool = False) -> None:
    """Remove stale build_test_v2_* dirs before a run.

    Purge is CONDITIONAL on the test set changing (new/removed tests
    invalidate the CMake GLOB → must reconfigure from scratch); *force*
    (``--purge``) removes everything for a deterministic-from-scratch run.
    A warm build dir survives, so ``runner.run_config``'s configure-skip
    (keyed by the cmake-args fingerprint) makes single-test runs
    near-free after the first — the agent's ~40 test.py calls per loop
    iteration only pay configure once.  Measured: configure ~25 s × 4
    configs ≈ 100 s was ~97% of a single-test run's wall time.

    The stale-artifact guarantee that motivated the historical
    unconditional purge (false BUILD_FAIL from a failed conversion's
    leftover .cpp) is now enforced at the precise site: ``run_config``
    deletes the failing test's ``gen/<test>`` on CONVERT_FAIL, without
    nuking the other ~900 tests' build cache.
    """
    import shutil
    tests = runner.discover_tests()
    for bd in sorted(PROJECT_ROOT.glob('build_test_v2_*')):
        if not bd.is_dir():
            continue
        if not force and not _test_list_changed(bd, tests):
            continue
        shutil.rmtree(bd)
        log.action(f"{bd.name}", action=Action.PURGE)


def _snapshot_test_list(bd: Path, tests: list[str]) -> None:
    """Record the test set that built *bd* (see _test_list_changed)."""
    try:
        (bd / _TEST_LIST_SNAPSHOT).write_text(
            '\n'.join(sorted(tests)) + '\n', encoding='utf-8')
    except OSError:
        pass  # non-fatal; next run treats a missing snapshot as stale


def _kind_of(name: str) -> str:
    return runner.classify_test(name)


def _make_progress(tests, args) -> 'progress.TestProgress':
    """Build the live progress display.

    Per-phase bar: each pipeline stage (convert / build / diff) is its
    own [k/N] counter starting from 0, showing the current stem + op.
    Counts live only in the final summary table (stem-folded)."""
    return progress.TestProgress(verbose=args.verbose)


def cmd_list(args) -> int:
    for t in runner.discover_tests():
        kind = _kind_of(t)
        tag = f" [{kind}]"
        print(f"{t}{tag}")
    return 0


def _report(results: list, prog=None) -> list:
    """Show results (display policy lives in edd.progress).

    ``prog`` — the TestProgress used during the run: its ``finish`` prints
    the permanent failure lines + summary + grouped table.  Without a live
    progress (e.g. ``report`` subcommand) just the table is printed.
    Returns the failing results (BAD_STATUSES).
    """
    bad = [r for r in results if r.status in BAD_STATUSES]
    if prog is not None:
        prog.finish(results)
    else:
        progress.summary_table(results)
    return bad


def cmd_run(args) -> int:
    # Wall-clock per phase, printed at the end.  The runner already emits a
    # timestamped line per event, but nothing aggregates it, so "which phase
    # costs what" could only be answered by reading the log by hand — and the
    # unit phase (one pytest pass, not one per config) was not visible at all.
    import time
    _t0 = time.monotonic()
    _marks: list[tuple[str, float]] = []

    def _mark(label: str) -> None:
        _marks.append((label, time.monotonic()))

    # todo_v2.yml is synced after EVERY run (full or partial) — the old
    # `update` subcommand is gone, its behavior is unconditional now.
    # The table is the pure sectioned YAML (no legacy .md migration); a
    # corrupted file must stop the run before it gets overwritten (never
    # rebuilt from an empty table, which would lose human-managed entries).
    try:
        todo_v2.parse(TODO_PATH)
    except todo_v2.TodoFormatError as e:
        log.action(f"existing todo_v2.yml invalid — refusing to overwrite: "
                   f"{e}", action=Action.ERROR)
        return 1
    _mark('validate todo_v2.yml')
    tests = args.names or None
    if args.filter:
        all_t = runner.discover_tests()
        tests = [t for t in all_t if args.filter.lower() in t.lower()]
        if args.names:
            tests = [t for t in tests if t in args.names]
    if args.kind:
        tests = [t for t in (tests or runner.discover_tests())
                 if runner.classify_test(t) == args.kind]
        if not tests:
            log.action(f"{C['yellow']}no {args.kind} tests selected"
                       f"{C['reset']}", action=Action.INFO)
            return 0
    _mark('resolve test set')
    purge_build_dirs(force=args.purge)
    _mark('purge build dirs')
    prog = _make_progress(tests, args)
    # Per-KIND timing.  The phase table above says "run tests took N
    # seconds"; this says which class it went to (unit / e2e_single /
    # e2e_multi / codegen_check / runtime / custom).  Tests of a kind run
    # in one parallel pool alongside the others, so the honest wall figure
    # is the window from that kind's first start to its last finish, and
    # the sum of per-test elapsed is reported beside it as the work total
    # (it exceeds the wall exactly by the parallelism).
    _by_kind: dict[str, list[tuple[float, float]]] = {}

    def _record(r) -> None:
        kind = runner.classify_test(r.test)
        end = time.monotonic()
        _by_kind.setdefault(kind, []).append((end - r.elapsed, end))
        prog.update(r)

    results = runner.run_all(tests, fc=args.fc, int8=args.i,
                             jobs=None, mode=args.mode, cc=args.cc,
                             on_result=_record)
    _mark('run tests (build + ctest)')
    runner.save_results(results)
    _mark('save results')
    # Every run updates todo_v2.yml, unconditionally (full or partial):
    # incremental status sync for the tests THIS run touched — a PASS
    # removes that config from the entry (empty configs → done), a failure
    # records the config; tests new to the suite are appended.  No
    # post-run cleanup exists: entries are only ever created for tests
    # that actually exist (the sync appends from discover_tests()), so
    # stale open entries cannot be generated in the first place.
    verify.sync_todo_v2_incremental(results)
    _mark('sync todo_v2.yml')
    for bd in PROJECT_ROOT.glob('build_test_v2_*'):
        if bd.is_dir():
            _snapshot_test_list(bd, runner.discover_tests())
    _mark('snapshot test list')

    _print_phase_times(_marks, time.monotonic() - _t0, _t0)
    _print_kind_times(_by_kind)
    return 1 if _report(results, prog) else 0


def _print_kind_times(by_kind: dict) -> None:
    """Wall clock per test KIND, sorted by it (slowest first).

    The phase table answers "which stage costs what"; this answers the
    question it cannot — which CLASS the run-time went to.  A kind's window
    is its first start to its last finish (kinds share the machine, so
    windows overlap); the ``work`` column is the sum of per-test elapsed
    times and exceeds the window by exactly the parallelism, which is what
    makes the two readable together.
    """
    if not by_kind:
        return
    log.action(f"timing — per test kind ({len(by_kind)} kinds; window is "
               f"first-start..last-finish, work is the sum of per-test "
               f"elapsed)", action=Action.INFO)
    rows = []
    for kind, spans in by_kind.items():
        start = min(s for s, _ in spans)
        end = max(e for _, e in spans)
        work = sum(e - s for s, e in spans)
        rows.append((kind, end - start, work, len(spans)))
    rows.sort(key=lambda r: -r[1])
    for kind, win, work, n in rows:
        log.action(f"  kind {kind} — window {win:.1f}s, work {work:.1f}s, "
                   f"n={n}", action=Action.INFO)


def _print_phase_times(marks: list, total: float, t0: float) -> None:
    """The wall-clock each phase of ``run`` took, plus the total.

    The runner logs a timestamped line per event but aggregates nothing, so
    the cost of a phase was only obtainable by diffing log timestamps by
    hand.  This is the summary the gate is usually asked for ("how long is
    the unit phase?").  Phases are printed in order with their share, so a
    phase that dominates is obvious without arithmetic.

    ``t0`` is the run's start: marks hold absolute ``monotonic()`` values,
    so the first delta must be measured from the start, not from zero.
    """
    if not marks:
        return
    print()
    print(f"{'phase':<28} {'wall':>9}  {'share':>6}")
    prev = t0
    for label, at in marks:
        dt = at - prev
        prev = at
        share = (dt / total * 100) if total > 0 else 0.0
        print(f"{label:<28} {dt:>8.1f}s  {share:>5.1f}%")
    print(f"{'TOTAL':<28} {total:>8.1f}s")


def cmd_report(args) -> int:
    if not runner.RESULTS_YAML.exists():
        log.action("no fingerprints file — run `run` first",
                   action=Action.INFO)
        return 1
    results = runner.cached_results()
    return 1 if _report(results) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description='ALForce Test Runner (v2)')
    sub = ap.add_subparsers(dest='cmd')

    p_list = sub.add_parser('list', help='list discovered tests')
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser('run', help='run tests and save fingerprints')
    p_run.add_argument('names', nargs='*')
    p_run.add_argument('--filter', default='', help='filter by name substring')
    p_run.add_argument('--fc', default=None, help='fortran compiler (default: both)')
    p_run.add_argument('-i', type=int, choices=[4, 8], default=None,
                       help='integer size (default: both)')
    p_run.add_argument('--purge', action='store_true',
                       help='full clean-build purge (default: only when the '
                            'test set changed)')
    p_run.add_argument('--mode', '-m', choices=['debug', 'release', 'd', 'r'],
                       default='release')
    p_run.add_argument('--kind', choices=list(runner.ALL_KINDS), default=None,
                       help='only run tests of this kind (e2e_single/e2e_multi/'
                            'codegen_check/unit)')
    p_run.add_argument('--cc', default='g++')
    p_run.add_argument('-v', '--verbose', action='store_true',
                       help='one progress line per test, config-tagged')
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser('report', help='summarize saved fingerprints')
    p_rep.set_defaults(func=cmd_report)

    args = ap.parse_args()
    if args.cmd is None:
        # Bare `test.py` defaults to `run` (full suite, all configs) —
        # the old `update` behavior (full run + todo_v2.yml sync) is now
        # the default, so there is no separate subcommand.
        args.func = cmd_run
        args.names = []
        args.filter = ''
        args.kind = None
        args.fc = None
        args.i = None
        args.mode = 'release'
        args.cc = 'g++'
        args.verbose = False
        args.purge = False
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
