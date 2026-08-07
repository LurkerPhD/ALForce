#!/usr/bin/env python3
"""scripts_v2/test.py — test runner v2 (subcommand CLI).

Subcommands:
  list                      list discovered tests
  run [tests...]            run tests (default: all) and save fingerprints
      --filter STR  --fc FC  -i 4|8  -j N  --mode debug|release  --cc CC
  update                    run all configs + pytest unit tests, write
                            todo_v2.yml from the failures
  report                    summarize saved fingerprints

With no subcommand, `update` is the default (full run + todo_v2.yml sync).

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
from edd import log
from edd.log import C  # noqa: E402

TODO_PATH = PROJECT_ROOT / 'todo_v2.yml'

BAD_STATUSES = {runner.BUILD_FAIL, runner.CONVERT_FAIL,
                runner.CPP_BUILD_FAIL, runner.FORTRAN_BUILD_FAIL,
                runner.DIFF, runner.TIMEOUT, runner.NOT_FOUND}


def purge_build_dirs() -> None:
    """Remove every build_test_v2_* dir before a run.

    User decision: every test.py run starts from a clean build.  A failed
    conversion (e.g. a gap test that reproduces a bug) leaves the previous
    .cpp in gen/<test>, and ninja's incremental build can then report a
    BUILD_FAIL from that stale artifact — an intermittent false failure
    that vanishes on re-run (seen with 6 gap tests in the 2026-08-07 full
    run).  Purge guarantees results come from current src/, at the cost of
    a full rebuild per run.
    """
    import shutil
    for bd in sorted(PROJECT_ROOT.glob('build_test_v2_*')):
        if bd.is_dir():
            shutil.rmtree(bd)
            log.info(f"purged {bd.name}")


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
            log.info(f"{C['yellow']}no {args.kind} tests selected{C['reset']}")
            return 0
    purge_build_dirs()
    prog = _make_progress(tests, args)
    results = runner.run_all(tests, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode, cc=args.cc,
                             on_result=prog.update)
    runner.save_results(results)
    # Per-config progress: merge this run's results into todo_v2.yml so a
    # PASS on one config advances the entry (configs shrink; empty → done)
    # without waiting for the full matrix (which `update` does).
    verify.sync_todo_v2_incremental(results)
    return 1 if _report(results, prog) else 0


def cmd_update(args) -> int:
    from edd import verify
    todo_v2.migrate_legacy(PROJECT_ROOT / 'todo_v2.md', TODO_PATH)
    # Validate the existing table FIRST — a corrupted file must stop the
    # update before the full run (and never be rebuilt from an empty
    # table, which would lose human-managed entries).
    try:
        todo_v2.parse(TODO_PATH)
    except todo_v2.TodoFormatError as e:
        log.error(f"existing todo_v2.yml invalid — refusing to overwrite: {e}")
        return 1
    purge_build_dirs()
    prog = _make_progress(None, args)
    results = runner.run_all(None, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode,
                             on_result=prog.update)
    runner.save_results(results)
    _report(results, prog)

    # Reconcile the full status table: move every test entry between
    # open/done/skip per the latest results; append newly discovered
    # tests; drop entries for removed tests; keep human-managed entries
    # (requirement, ...) untouched.  Same helper the TDD full-regression
    # gate uses — one source of truth for result→todo sync.
    verify.sync_todo_v2_from_results(results)
    return 1 if sum(1 for e in todo_v2.parse(TODO_PATH)
                    if e.status == 'open') else 0


def cmd_report(args) -> int:
    if not runner.RESULTS_YAML.exists():
        log.info(f"no fingerprints file — run `run` first")
        return 1
    results = runner.cached_results()
    return 1 if _report(results) else 0


def main() -> int:
    ap = argparse.ArgumentParser(description='DeepF2C Test Runner (v2)')
    sub = ap.add_subparsers(dest='cmd')

    p_list = sub.add_parser('list', help='list discovered tests')
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser('run', help='run tests and save fingerprints')
    p_run.add_argument('names', nargs='*')
    p_run.add_argument('--filter', default='', help='filter by name substring')
    p_run.add_argument('--fc', default=None, help='fortran compiler (default: both)')
    p_run.add_argument('-i', type=int, choices=[4, 8], default=None,
                       help='integer size (default: both)')
    p_run.add_argument('-j', '--jobs', type=int, default=16)
    p_run.add_argument('--mode', '-m', choices=['debug', 'release', 'd', 'r'],
                       default='release')
    p_run.add_argument('--kind', choices=list(runner.ALL_KINDS), default=None,
                       help='only run tests of this kind (e2e_single/e2e_multi/'
                            'convert_only/unit)')
    p_run.add_argument('--cc', default='g++')
    p_run.add_argument('-v', '--verbose', action='store_true',
                       help='one progress line per test, config-tagged')
    p_run.set_defaults(func=cmd_run)

    p_upd = sub.add_parser('update', help='run all + write todo_v2.yml')
    p_upd.add_argument('--fc', default=None)
    p_upd.add_argument('-i', type=int, choices=[4, 8], default=None)
    p_upd.add_argument('-j', '--jobs', type=int, default=16)
    p_upd.add_argument('--mode', '-m', choices=['debug', 'release', 'd', 'r'],
                       default='release')
    p_upd.add_argument('-v', '--verbose', action='store_true',
                       help='one progress line per test, config-tagged')
    p_upd.set_defaults(func=cmd_update)

    p_rep = sub.add_parser('report', help='summarize saved fingerprints')
    p_rep.set_defaults(func=cmd_report)

    args = ap.parse_args()
    if args.cmd is None:
        # Bare `test.py` defaults to `update`: full run + todo_v2.yml sync.
        args.func = cmd_update
        args.fc = None
        args.i = None
        args.jobs = 16
        args.mode = 'release'
        args.verbose = False
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
