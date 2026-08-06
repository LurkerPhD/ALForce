#!/usr/bin/env python3
"""scripts_v2/run.py — test runner v2 (subcommand CLI).

Subcommands:
  list                      list discovered tests
  run [tests...]            run tests (default: all) and save results/
      --filter STR  --fc FC  -i 4|8  -j N  --mode debug|release  --cc CC
  update                    run all configs + pytest unit tests, write
                            todo_v2.md from the failures
  report                    summarize saved results/

Exit code: any FAIL/DIFF/TIMEOUT/BUILD_FAIL/NOT_FOUND → 1 (never 0 on
failure — this is the v2 contract that replaces v1's ambiguous behavior).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts' / 'util'))

from edd import runner, todo_v2  # noqa: E402
from edd.config import PROJECT_ROOT  # noqa: E402
from edd.log import C, ts  # noqa: E402

RESULTS_DIR = PROJECT_ROOT / 'results'
TODO_PATH = PROJECT_ROOT / 'todo_v2.md'

BAD_STATUSES = {runner.BUILD_FAIL, runner.DIFF, runner.TIMEOUT,
                runner.NOT_FOUND}


def _run_unit_tests() -> list[str]:
    """Run pytest on tests/unit; return failing node IDs."""
    import subprocess
    vr = subprocess.run([sys.executable, '-m', 'pytest',
                         str(PROJECT_ROOT / 'tests' / 'unit'),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=600)
    failures: list[str] = []
    for line in (vr.stdout or '').splitlines():
        s = line.strip()
        if s and not s.startswith(('=', '-', 'pytest', 'tests/unit')):
            # pytest failure lines are like "tests/unit/test_x.py::test_y"
            if '::' in s and 'FAILED' in s:
                node = s.split('FAILED')[0].strip().split()[-1]
                failures.append(node.split('::')[-1])
    if vr.returncode != 0:
        print(f"{ts()} pytest unit tests: {len(failures)} failed")
    return failures


def cmd_list(args) -> int:
    for t in runner.discover_tests():
        tag = ' [convert_only]' if runner.is_convert_only(t) else ''
        print(f"{t}{tag}")
    return 0


def cmd_run(args) -> int:
    tests = args.names or None
    if args.filter:
        all_t = runner.discover_tests()
        tests = [t for t in all_t if args.filter.lower() in t.lower()]
        if args.names:
            tests = [t for t in tests if t in args.names]
    results = runner.run_all(tests, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode, cc=args.cc)
    runner.save_results(results, RESULTS_DIR)
    print(f"{ts()} {runner.summary(results)}")
    bad = [r for r in results if r.status in BAD_STATUSES]
    for r in bad:
        print(f"    {C['red']}{r.status:<11}{C['reset']} {r.test} "
              f"[{r.config}] {r.detail}")
    return 1 if bad else 0


def cmd_update(args) -> int:
    results = runner.run_all(None, fc=args.fc, int8=args.i,
                             jobs=args.jobs, mode=args.mode)
    runner.save_results(results, RESULTS_DIR)
    unit_failures = _run_unit_tests()
    print(f"{ts()} {runner.summary(results)}")

    failures = runner.aggregate_failures(results)
    try:
        existing = todo_v2.parse(TODO_PATH)
    except todo_v2.TodoFormatError as e:
        print(f"{ts()} {C['red']}ERROR:{C['reset']} existing todo_v2.md invalid: {e}")
        existing = []
    entries = todo_v2.generate(failures, unit_failures, existing)
    todo_v2.write(TODO_PATH, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    print(f"{ts()} {C['green']}todo_v2.md updated{C['reset']} — {n_open} open entries")
    return 1 if (failures or unit_failures) else 0


def cmd_report() -> int:
    if not RESULTS_DIR.exists():
        print(f"{ts()} no results/ directory — run `run` first")
        return 1
    results: list[runner.RunResult] = []
    for f in sorted(RESULTS_DIR.glob('*.json')):
        results.append(runner.RunResult.from_dict(
            __import__('json').loads(f.read_text())))
    print(f"{ts()} {runner.summary(results)}")
    bad = [r for r in results if r.status in BAD_STATUSES]
    for r in bad:
        print(f"    {C['red']}{r.status:<11}{C['reset']} {r.test} [{r.config}] {r.detail}")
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
    p_run.add_argument('--cc', default='g++')
    p_run.set_defaults(func=cmd_run)

    p_upd = sub.add_parser('update', help='run all + write todo_v2.md')
    p_upd.add_argument('--fc', default=None)
    p_upd.add_argument('-i', type=int, choices=[4, 8], default=None)
    p_upd.add_argument('-j', '--jobs', type=int, default=16)
    p_upd.add_argument('--mode', '-m', choices=['debug', 'release', 'd', 'r'],
                       default='release')
    p_upd.set_defaults(func=cmd_update)

    p_rep = sub.add_parser('report', help='summarize results/')
    p_rep.set_defaults(func=cmd_report)

    args = ap.parse_args()
    return args.func(args)


if __name__ == '__main__':
    sys.exit(main())
