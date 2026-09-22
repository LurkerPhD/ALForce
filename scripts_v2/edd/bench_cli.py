"""Run a corpus's acceptance plan, from the command line.

The three per-corpus benchmark programs this replaces each had their own CLI
(``-x`` here, ``-b`` there, ``-d`` again) and their own summary.  There is one
mechanism now, so there is one command, and it takes the thing that describes
the corpus: its plan.

    # the whole plan
    python3 -m scripts_v2.edd.bench_cli build_mystran

    # one case, and whatever it restarts from
    python3 -m scripts_v2.edd.bench_cli build_mystran --case bar_01
    python3 -m scripts_v2.edd.bench_cli build_mystran --case D01-01-1C

    # what the plan would discover and run, without running it
    python3 -m scripts_v2.edd.bench_cli build_mystran --list

Exit status is the plan's verdict: 0 when the plan's own summary is met, 1
otherwise.  That is the contract the callers of the old scripts relied on —
``isolate_stem_check.py`` and ``build_nastran_manual.sh`` both branch on it —
so it is what this preserves.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import bench, bench_suite
from .runner import _resolve_jobs

#: Where a corpus's plan lives, under its build directory.
PLAN_NAME = 'verification_plan.json'


def _target(plan, build_dir: Path, exe: Path | None) -> Path | None:
    """Where the product under test is, when the plan names one.

    A product corpus's binary is not always at the same place: the harness
    passes it explicitly, a mixed build puts it under ``curr/bin``, and a
    reference tree under the tree's own ``bin``.  The search order is the one
    that makes ``-b <tree>`` mean what a caller expects — the build being
    TESTED — and ``--exe`` overrides it, as the old ``-x`` did.
    """
    if exe is not None:
        return Path(exe)
    if plan.target.kind != 'product':
        return None
    name = plan.target.product
    for candidate in (build_dir / 'curr' / 'bin' / name,
                      build_dir / 'bin' / name):
        if candidate.is_file():
            return candidate
    return build_dir / 'curr' / 'bin' / name


def _plan_and_env(build_dir: Path, origin: Path | None,
                  exe: Path | None = None):
    from src.verification_plan import VerificationPlan
    plan = VerificationPlan.load(build_dir / PLAN_NAME)
    cfg = {'target_dir': str(build_dir), 'tree_root': str(build_dir),
           'protocol': str(build_dir / 'protocol_fortran.json'),
           '_config_dir': build_dir}
    env = bench.plan_env(plan, build_dir, cfg,
                         origin_dir=origin or build_dir / 'origin_release',
                         exe_path=_target(plan, build_dir, exe))
    return plan, env


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        description='Run a corpus\'s acceptance plan (verification_plan.json)')
    p.add_argument('build_dir',
                   help='the corpus build tree holding verification_plan.json')
    p.add_argument('--case', '-t', action='append', default=[],
                   metavar='ID',
                   help='run only this case (repeatable); its restart '
                        'prerequisites are included automatically')
    p.add_argument('--origin', '-b', type=Path, default=None,
                   help='the golden origin (default: <build>/origin_release)')
    p.add_argument('--exe', '-x', type=Path, default=None,
                   help='the binary under test (default: <build>/curr/bin/'
                        '<product>, then <build>/bin/<product>)')
    p.add_argument('--jobs', '-j', type=int, default=None,
                   help='parallelism for a suite run (default: all cores)')
    p.add_argument('--list', action='store_true',
                   help='print the cases the plan discovers, and stop')
    args = p.parse_args(argv)

    build_dir = Path(args.build_dir).resolve()
    if not (build_dir / PLAN_NAME).is_file() and \
            not (build_dir / (PLAN_NAME + '.gz')).is_file():
        print(f'ERROR: no {PLAN_NAME} under {build_dir}', file=sys.stderr)
        return 1

    plan, env = _plan_and_env(build_dir, args.origin, args.exe)
    if args.jobs:
        env.jobs = args.jobs
    else:
        env.jobs = _resolve_jobs(None)

    if args.list:
        for case in bench_suite.discover(plan, env):
            print(case.id)
        return 0

    result = bench_suite.run(plan, env, only=args.case or None)
    print(result.output, end='')
    if not result.ok and result.counts.crash:
        # A crash is not a difference: say so in the status too, so a caller
        # branching on the exit code does not read "it ran and differed".
        return 2
    return 0 if result.ok else 1


if __name__ == '__main__':
    sys.exit(main())
