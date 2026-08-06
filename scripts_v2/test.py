#!/usr/bin/env python3
"""scripts_v2/test.py — test runner v2 (subcommand CLI).

Subcommands:
  list                      list discovered tests
  run [tests...]            run tests (default: all) and save results/
      --filter STR  --fc FC  -i 4|8  -j N  --mode debug|release  --cc CC
  update                    run all configs + pytest unit tests, write
                            todo_v2.yml from the failures
  report                    summarize saved results/

Exit code: any FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND → 1 (never 0 on
failure — this is the v2 contract that replaces v1's ambiguous behavior).
"""


import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts' / 'util'))

from edd import count, runner, todo_v2  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from edd import log
from edd.log import C, ts  # noqa: E402

RESULTS_DIR = runner.RESULTS_DIR  # tests/cache/results
TODO_PATH = PROJECT_ROOT / 'todo_v2.yml'

BAD_STATUSES = {runner.BUILD_FAIL, runner.DIFF, runner.TIMEOUT,
                runner.NOT_FOUND}


def _kind_of(name: str) -> str:
    return runner.classify_test(name)


def cmd_list(args) -> int:
    for t in runner.discover_tests():
        kind = _kind_of(t)
        tag = f" [{kind}]"
        print(f"{t}{tag}")
    return 0


def _report(results: list, verbose: bool) -> list:
    """Show results.

    verbose  → one progress line per test, config-tagged (not grouped by
               config): ``[i/n] STATUS test [config]`` (v1-style counting).
    always   → summary line; without verbose, also the failure list.
    Returns the failing results (BAD_STATUSES).
    """
    bad = [r for r in results if r.status in BAD_STATUSES]
    if verbose:
        total = len(results)
        ordered = sorted(results, key=lambda r: (r.config, r.test))
        for i, r in enumerate(ordered, 1):
            tag = log.color(r.status,
                            'green' if r.status == runner.PASS else 'red')
            log.raw(f"[{i:>4}/{total}] {tag:<11} {r.test} [{r.config}]")
    log.info(f"{count.test_summary(results)}")
    if not verbose:
        for r in sorted(bad, key=lambda r: (r.config, r.test)):
            log.fail(f"{r.status:<11} {r.test} [{r.config}] {r.detail}")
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
    results = runner.run_all(tests, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode, cc=args.cc)
    runner.save_results(results, RESULTS_DIR)
    return 1 if _report(results, args.verbose) else 0


def cmd_update(args) -> int:
    todo_v2.migrate_legacy(PROJECT_ROOT / 'todo_v2.md', TODO_PATH)
    # Validate the existing table FIRST — a corrupted file must stop the
    # update before the full run (and never be rebuilt from an empty
    # table, which would lose human-managed entries).
    try:
        entries = todo_v2.parse(TODO_PATH)
    except todo_v2.TodoFormatError as e:
        log.error(f"existing todo_v2.yml invalid — refusing to overwrite: {e}")
        return 1
    results = runner.run_all(None, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode)
    runner.save_results(results, RESULTS_DIR)
    _report(results, args.verbose)

    # Reconcile the full status table: move every test entry between
    # open/done/skip per the latest results; append newly discovered
    # tests; drop entries for removed tests; keep human-managed entries
    # (requirement, ...) untouched.
    known = {t: runner.classify_test(t) for t in runner.discover_tests()}
    bl_all = set().union(*runner.load_blacklist().values())
    entries = todo_v2.sync_with_results(entries, results, known, bl_all)
    todo_v2.write(TODO_PATH, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    log.info(f"{C['green']}todo_v2.yml updated{C['reset']} — {n_open} open entries")
    return 1 if n_open else 0


def cmd_report(args) -> int:
    if not RESULTS_DIR.exists():
        log.info(f"no results/ directory — run `run` first")
        return 1
    results: list[runner.RunResult] = []
    for f in sorted(RESULTS_DIR.glob('*.json')):
        results.append(runner.RunResult.from_dict(
            __import__('json').loads(f.read_text())))
    log.info(f"{count.test_summary(results)}")
    bad = [r for r in results if r.status in BAD_STATUSES]
    for r in bad:
        log.fail(f"{r.status:<11} {r.test} [{r.config}] {r.detail}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description='DeepF2C Test Runner (v2)')
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_list = sub.add_parser('list', help='list discovered tests')
    p_list.set_defaults(func=cmd_list)

    p_run = sub.add_parser('run', help='run tests and save results/')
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

    p_rep = sub.add_parser('report', help='summarize results/')
    p_rep.set_defaults(func=cmd_report)

    args = ap.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
