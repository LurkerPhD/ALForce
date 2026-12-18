#!/usr/bin/env python3
"""scripts_v2/test.py — test runner v2 (subcommand CLI).

Subcommands:
  list                      list discovered tests
  run [tests...]            run tests (default: all) and save fingerprints
      --filter STR  --suite NAME|PATH  --affected [--base REV]
      --fc FC  -i 4|8  -j N  --mode debug|release|fast|matrix  --cc CC
      --dir DIR     run an ALTERNATIVE test tree instead of <repo>/tests
  report                    summarize saved fingerprints

Every run syncs the todo table (the old `update` subcommand is gone — its
full-suite reconcile is now the default behavior).  With no subcommand,
`run` is the default (full suite, all configs).

Exit code: any FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND → 1 (never 0 on
failure — this is the v2 contract that replaces v1's ambiguous behavior).
"""


import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts_v2' / 'util'))

from edd import runner, store, todo_v2  # noqa: E402
from edd import verify  # noqa: E402
from edd import lock  # noqa: E402
from edd import progress  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from alcorpora.verify import log
from alcorpora.verify.log import Action  # noqa: E402
from alcorpora.verify.log import C  # noqa: E402

TODO_PATH = store.default_db_path()

BAD_STATUSES = {runner.BUILD_FAIL, runner.CONVERT_FAIL,
                runner.CPP_BUILD_FAIL, runner.FORTRAN_BUILD_FAIL,
                runner.DIFF, runner.TIMEOUT, runner.NOT_FOUND}


def _kind_of(name: str) -> str:
    return runner.classify_test(name)


def _resolve_suite_file(suite: str) -> Path:
    """Resolve a suite name below tests/suites or an explicit file path."""
    candidate = Path(suite).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    base = PROJECT_ROOT / 'tests' / 'suites'
    named = base / candidate
    if not named.suffix:
        named = named.with_suffix('.txt')
    if named.is_file():
        return named.resolve()
    raise FileNotFoundError(f"suite manifest not found: {suite}")


def _read_suite(path: Path, discovered: set[str]) -> list[str]:
    """Read a strict manifest; a missing stem is never silently skipped."""
    names = []
    missing = []
    for line_number, raw in enumerate(path.read_text().splitlines(), 1):
        value = raw.strip()
        if not value or value.startswith('#'):
            continue
        if value not in discovered:
            missing.append(f'{value} (line {line_number})')
        else:
            names.append(value)
    if missing:
        raise ValueError('NOT_FOUND in suite manifest: ' + ', '.join(missing))
    if not names:
        raise ValueError(f'NOT_FOUND: suite manifest is empty: {path}')
    if len(names) != len(set(names)):
        raise ValueError(f'duplicate stems in suite manifest: {path}')
    return names


def _filter_kind(tests: list[str] | None, kind: str) -> list[str]:
    """Apply kind filtering without turning an explicit empty selection into all tests."""
    candidates = runner.discover_tests() if tests is None else tests
    return [test for test in candidates if runner.classify_test(test) == kind]


def _resolve_affected(base: str) -> tuple[list[str], str, int]:
    """Read or build the complete impact index against *base*, then resolve the diff."""
    from build_impact_index import (DB_PATH, SCHEMA_VERSION, _git_src_digest,
                                    _inventory_digest, _tracked_tests,
                                    affected_selection, build_index)

    runner.set_test_dir(None)
    rebuild = True
    if DB_PATH.is_file():
        try:
            conn = sqlite3.connect(f'file:{DB_PATH}?mode=ro', uri=True)
            meta = dict(conn.execute('SELECT key,value FROM meta'))
            conn.close()
            rebuild = (meta.get('schema_version') != SCHEMA_VERSION
                       or meta.get('scope') != 'complete'
                       or meta.get('base_src_digest') != _git_src_digest(base)
                       or meta.get('inventory_digest') !=
                       _inventory_digest(_tracked_tests()))
        except sqlite3.Error:
            rebuild = True
    errors = 0
    if rebuild:
        log.action(f'[affected] building or refreshing the coverage impact index for {base}',
                   action=Action.INFO)
        _, errors = build_index(rev=base)
    names, reason = affected_selection(base)
    return names, reason, errors


def _make_progress(tests, args) -> 'progress.TestProgress':
    """Build the live progress display.

    Per-phase bar: each pipeline stage (convert / build / diff) is its
    own [k/N] counter starting from 0, showing the current stem + op.
    Counts live only in the final summary table (stem-folded)."""
    return progress.TestProgress(verbose=args.verbose)


def _apply_test_dir(args) -> int:
    """Point the run at ``--dir``'s test tree, when one was given.

    Every reader — discovery, classification, the cache fingerprint, the
    configure driver — reads the tree out of ``edd.runner``'s module globals,
    so moving it is ONE call, made before anything is discovered.  A missing
    tree is refused rather than run: an empty discovery would report "0 tests"
    and exit 0, which is the one outcome a harness must never produce for a
    mistyped path.
    """
    root = getattr(args, 'dir', None)
    if not root:
        runner.set_test_dir(None)
        return 0
    p = Path(root).expanduser().resolve()
    if not p.is_dir():
        log.action(f"--dir {root} is not a directory (resolved: {p})",
                   action=Action.ERROR)
        return 1
    runner.set_test_dir(p)
    log.action(f"[dir] test tree — {runner.TEST_DIR}", action=Action.INFO)
    return 0


def cmd_list(args) -> int:
    if _apply_test_dir(args):
        return 1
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
    # edd/tdd gate) that started while this one is live would rebuild a tree
    # this run is building — measured to leave a half-built build dir and turn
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

    # The test tree, before ANY discovery: everything below — the test set
    # resolution, the kind dispatch, the build dirs — reads it from the
    # module, so a rebind later in the run would leave this run describing
    # one tree and building another.
    if _apply_test_dir(args):
        return 1
    _mark('resolve test tree')
    affected_mode = None
    if getattr(args, 'affected', False):
        if args.dir or getattr(args, 'suite', None) or args.names or args.filter:
            log.action('--affected cannot be combined with --dir, --suite, '
                       'names, or --filter', action=Action.ERROR)
            return 1
        affected_mode = args.mode or 'fast'
        if affected_mode not in ('fast', 'matrix'):
            log.action('--affected requires --mode fast or --mode matrix',
                       action=Action.ERROR)
            return 1
        try:
            selected, reason, index_errors = _resolve_affected(args.base)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as e:
            log.action(f'--affected failed: {e}', action=Action.ERROR)
            return 1
        log.action(f'[affected] {reason}; selected {len(selected)} stems',
                   action=Action.INFO)
        if index_errors:
            log.action(f'[affected] {index_errors} coverage conversions failed; '
                       'those stems remain included conservatively',
                       action=Action.INFO)
        if not selected:
            return 0
        args.names = selected
        if affected_mode == 'fast':
            if args.fc is None:
                args.fc = 'gfortran'
            if args.i is None:
                args.i = 4
    elif args.mode in ('fast', 'matrix'):
        log.action('--mode fast|matrix is only valid with --affected',
                   action=Action.ERROR)
        return 1
    suite_names = None
    if getattr(args, 'suite', None):
        try:
            suite_path = _resolve_suite_file(args.suite)
            suite_names = _read_suite(suite_path,
                                      set(runner.discover_tests()))
        except (OSError, ValueError) as e:
            log.action(str(e), action=Action.ERROR)
            return 1

    # Open the queue before launching a run so a bad database fails early.
    todo_v2.parse(TODO_PATH)
    _mark('validate the todo table')
    tests = (args.names if affected_mode else (args.names or suite_names))
    if not affected_mode and args.names and not args.filter:
        known_set = set(runner.discover_tests())
        missing = [n for n in args.names if n not in known_set]
        if missing:
            log.action(f"Unknown test(s): {', '.join(missing)}",
                       action=Action.ERROR)
            return 1
    if args.names and suite_names:
        tests = [name for name in args.names if name in set(suite_names)]
    if args.filter:
        all_t = runner.discover_tests()
        tests = [t for t in all_t if args.filter.lower() in t.lower()]
        if args.names:
            tests = [t for t in tests if t in args.names]
        if suite_names is not None:
            suite = set(suite_names)
            tests = [t for t in tests if t in suite]
    if args.kind:
        tests = _filter_kind(tests, args.kind)
        if not tests:
            log.action(f"{C['yellow']}no {args.kind} tests selected"
                       f"{C['reset']}", action=Action.INFO)
            return 0
    _mark('resolve test set')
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

    run_mode = args.mode if args.mode in ('debug', 'release', 'd', 'r') else 'release'
    results = runner.run_all(tests, fc=args.fc, int8=args.i,
                             jobs=None, mode=run_mode, cc=args.cc,
                             on_result=_record)
    _mark('run tests (build + ctest)')
    # The results cache and the todo table describe THIS repository's suite: the
    # cache is keyed by test name, and the table is the human-managed work
    # queue the EDD loop reads.  A run over another tree (``--dir``) knows
    # nothing about either, so it writes neither — otherwise a fixture's test
    # names land in the todo table as entries for tests this repository does not
    # have.  A run without ``--dir`` is unaffected: the condition is true
    # whenever the tree is the default one, spelled out or not.
    if getattr(args, 'no_sync', False):
        log.action('[no-sync] read-only diagnostic run — results cache and '
                   'todo table untouched', action=Action.INFO)
    elif runner.TEST_DIR == runner.DEFAULT_TEST_DIR:
        runner.save_results(results)
        _mark('save results')
        # Every run updates the todo table, unconditionally (full or partial):
        # incremental status sync for the tests THIS run touched — a PASS
        # removes that config from the entry (empty configs → done), a failure
        # records the config; tests new to the suite are appended.  No
        # post-run cleanup exists: entries are only ever created for tests
        # that actually exist (the sync appends from discover_tests()), so
        # stale open entries cannot be generated in the first place.
        verify.sync_todo_v2_incremental(results, todo_path=TODO_PATH)
        _mark('sync the todo table')
    else:
        log.action(f"[dir] {runner.TEST_DIR} is not this repository's test "
                   f"tree — leaving its results cache and the todo table alone",
                   action=Action.INFO)

    _print_phase_times(_marks, time.monotonic() - _t0, _t0)
    _print_kind_times(_by_kind)
    explicit_selection = bool(
        affected_mode or args.names or getattr(args, 'suite', None) or args.filter
    )
    if explicit_selection and not results:
        log.action('Explicit test selection produced 0 results', action=Action.ERROR)
        return 1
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
    p_list.add_argument('--dir', default=None,
                        help='test tree to discover from (default: <repo>/tests)')
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser('run', help='run tests and save fingerprints')
    p_run.add_argument('names', nargs='*')
    p_run.add_argument('--dir', default=None,
                       help='test tree to run instead of <repo>/tests: every '
                            'kind is discovered under this root, with the '
                            'same layout (e2e_single/, e2e_multi/, '
                            'codegen_check/, codegen_check_multi/, unit/, '
                            'runtime/, e2e_gen/).  Each root gets its own '
                            'build dir')
    p_run.add_argument('--filter', default='', help='filter by name substring')
    p_run.add_argument('--suite', default=None,
                       help='run a strict manifest from tests/suites/<name>.txt '
                            'or an explicit manifest path')
    p_run.add_argument('--fc', default=None, help='fortran compiler (default: both)')
    p_run.add_argument('-i', type=int, choices=[4, 8], default=None,
                       help='integer size (default: both)')
    p_run.add_argument('--mode', '-m',
                       choices=['debug', 'release', 'd', 'r', 'fast', 'matrix'],
                       default=None)
    p_run.add_argument('--affected', action='store_true',
                       help='run tests selected from the source-function impact index')
    p_run.add_argument('--base', default='HEAD',
                       help='git revision to compare with --affected (default: HEAD)')
    p_run.add_argument('--kind', choices=list(runner.ALL_KINDS), default=None,
                       help='only run tests of this kind (e2e_single/e2e_multi/'
                            'codegen_check/unit)')
    p_run.add_argument('--cc', default='g++')
    p_run.add_argument('-v', '--verbose', action='store_true',
                       help='one progress line per test, config-tagged')
    p_run.add_argument('--no-sync', action='store_true',
                       help='run tests without updating results cache or todo table')
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser('report', help='summarize saved fingerprints')
    p_rep.set_defaults(func=cmd_report)

    args = ap.parse_args()
    if args.cmd is None:
        # Bare `test.py` defaults to `run` (full suite, all configs) —
        # the old `update` behavior (full run + the todo table sync) is now
        # the default, so there is no separate subcommand.
        args.func = cmd_run
        args.names = []
        args.filter = ''
        args.suite = None
        args.kind = None
        args.dir = None
        args.fc = None
        args.i = None
        args.mode = 'release'
        args.cc = 'g++'
        args.verbose = False
        args.no_sync = False
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
