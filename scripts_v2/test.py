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
from edd import lock  # noqa: E402
from edd import progress  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from alcorpora.verify import log
from alcorpora.verify.log import Action  # noqa: E402
from alcorpora.verify.log import C  # noqa: E402

TODO_PATH = PROJECT_ROOT / 'todo_v2.yml'

BAD_STATUSES = {runner.BUILD_FAIL, runner.CONVERT_FAIL,
                runner.CPP_BUILD_FAIL, runner.FORTRAN_BUILD_FAIL,
                runner.DIFF, runner.TIMEOUT, runner.NOT_FOUND}


_PURGE_TAG = '.purging'   # a build dir renamed out of the way, awaiting delete


_PURGE_TAG = '.purging'   # a build dir renamed out of the way, awaiting delete


def purge_build_dirs(force: bool = False) -> None:
    """Remove the build_test_v2_* dirs — only when ``--purge`` (force) is asked.

    There is no longer a CONDITIONAL purge.  It existed to force a reconfigure
    when the test set changed (new/removed tests invalidate the CMake GLOB),
    but the reconfigure is now decided from the whole input set — the
    fingerprint in ``flow.run_config`` covers the test set and every CMake
    source, and a reused dir is re-checked against its own registration — so a
    test-set change regenerates the build dir by itself, without being asked.
    Keeping a second, coarser staleness rule here would only be another way to
    be wrong: it deleted ALL FOUR configs (not just the one that changed) and,
    on a race, left a half-deleted dir behind.

    The removal is ``os.rename`` FIRST, then ``rmtree`` of the renamed tree.  A
    rename is one syscall, so the canonical name is either fully present or
    fully gone the instant it returns — a concurrent reader never sees a
    partially deleted tree.  That is the failure this fixes: an rmtree racing a
    writer failed with "Directory not empty" and left a half-deleted
    ``build_test_v2_i4_ifort`` (no build.ninja, no CMakeCache) that the next run
    then trusted, turning ~1700 tests into false BUILD_FAILs.  A crash or a
    writer holding files can now only leave ``build_test_v2_*.purging-<pid>``,
    which is inert and swept on the next run.
    """
    import os
    import shutil

    # Leftovers from a purge that did not finish deleting.  They are not build
    # dirs, so they are removed on EVERY run rather than left to accumulate.
    for stale in sorted(PROJECT_ROOT.glob(f'build_test_v2_*{_PURGE_TAG}-*')):
        shutil.rmtree(stale, ignore_errors=True)

    if not force:
        return
    for bd in sorted(PROJECT_ROOT.glob('build_test_v2_*')):
        # A renamed leftover is not a build dir to remove.
        if not bd.is_dir() or _PURGE_TAG in bd.name:
            continue
        tmp = bd.with_name(f'{bd.name}{_PURGE_TAG}-{os.getpid()}')
        try:
            os.rename(bd, tmp)
        except OSError:
            continue
        # Best-effort: if this does not finish, the sweep above catches it.
        shutil.rmtree(tmp, ignore_errors=True)
        log.action(f"{bd.name}", action=Action.PURGE)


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
    # One writer over the shared build tree.  A second `test.py run` (or an
    # edd/tdd gate) that started while this one is live would purge a tree this
    # run is building — measured to leave a half-deleted build dir and turn
    # ~1700 tests into false BUILD_FAILs.  Refuse rather than race; see
    # edd/lock.py for why this cannot deadlock.
    try:
        lock.acquire()
    except lock.Busy as e:
        log.action(str(e), action=Action.ERROR)
        return 1
    try:
        return _cmd_run_locked(args)
    finally:
        lock.release()


def _cmd_run_locked(args) -> int:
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
                       help='remove the build dirs first (a from-scratch run); '
                            'without it a warm dir is reused')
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
