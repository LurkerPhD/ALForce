"""Verification blocks: a gap test must FAIL on deepf2c and its Fortran
reference must build/run; full-regression gate after a fix.

All verification goes through the v2 runner (scripts_v2/test.py semantics:
FAIL/DIFF/TIMEOUT → non-zero exit), never through ad-hoc scripts.
"""


import subprocess
import sys
from pathlib import Path

from . import count, runner
from .config import PROJECT_ROOT
from . import log
from .log import C


def verify_test_fails(test_name: str, fc: str | None = None,
                      int8: int | None = None) -> bool:
    """True if deepf2c FAILs on *test_name* (the gap test reproduces the bug).

    A passing test is invalid — the TDD fix must make it green.
    """
    log.info(f"run {test_name} ...")
    results = runner.run_all([test_name], fc=fc, int8=int8)
    bad = {runner.NOT_FOUND, runner.BUILD_FAIL, runner.DIFF,
           runner.TIMEOUT}
    failed = any(r.status in bad for r in results)
    if failed:
        log.ok(f"deepf2c FAILs on {test_name} (expected)")
    else:
        log.fail(f"deepf2c PASSES on {test_name} — invalid test case")
    return failed


def verify_unit_test_fails(test_file: Path) -> bool:
    """True if ``pytest <test_file>`` FAILS (expected for a gap unit test)."""
    log.info(f"pytest {test_file.name} ...")
    vr = subprocess.run([sys.executable, '-m', 'pytest', str(test_file),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    for line in vout.splitlines()[-12:]:
        log.raw(f"      | {line}")
    if vr.returncode != 0:
        log.ok(f"unit test {test_file.name} FAILs (expected)")
        return True
    log.fail(f"unit test {test_file.name} PASSES — invalid test case")
    return False


def verify_test_passes_fortran(test_name: str) -> bool:
    """True if the Fortran reference executable exists, or a cached .txt
    proves Fortran already built and ran successfully."""
    for build_dir in sorted(PROJECT_ROOT.glob('build_test*')):
        if not build_dir.is_dir():
            continue
        for fc in ('ifort', 'gfortran'):
            exe = build_dir / 'gen' / test_name \
                / f'f2c_{test_name}_{runner.compiler_short(fc)}'
            if exe.exists():
                log.ok(f"Fortran binary found for {test_name} "
                      f"({build_dir.name}/{fc})")
                return True
    for txt in sorted(runner.CACHE_DIR.glob(f'{test_name}_*.txt')):
        if txt.stat().st_size > 0:
            log.ok(f"Fortran cached output found for {test_name} "
                  f"({txt.name})")
            return True
    log.fail(f"Fortran binary NOT found for {test_name}")
    return False


def verify_regression(entry, jobs: int = 16) -> bool:
    """Run the entry's test on ALL 4 configs; True when every config PASSes.

    *entry* is a todo_v2.Entry.  Per user decision, a fix is only accepted
    when the test passes on the full config matrix (ifort+gfortran × i4/i8),
    not just on the configs that originally failed.
    """
    test = entry.test or entry.id
    log.info(f"run {test} (all 4 configs) ...")
    results = runner.run_all([test], jobs=jobs)
    ok = all(r.status == runner.PASS for r in results)
    log.raw(f"    {count.test_summary(results)}")
    if ok:
        log.ok(f"{test} PASSES on all 4 configs")
    else:
        log.fail(f"{test} still failing")
    return ok


def run_full_regression(jobs: int = 16) -> bool:
    """Full-suite gate: run ALL tests on all 4 configs; True when all PASS.

    Runs after every accepted fix (per user decision) so a fix can never be
    committed while the suite is red.
    """
    log.info(f"full suite (all tests × 4 configs) ...")
    results = runner.run_all(None, jobs=jobs)
    log.raw(f"    {count.test_summary(results)}")
    bad = [r for r in results if r.status in (runner.BUILD_FAIL, runner.DIFF,
                                              runner.TIMEOUT, runner.NOT_FOUND)]
    for r in bad[:20]:
        log.raw(f"      {C['red']}{r.status:<11}{C['reset']} {r.test} [{r.config}]")
    if not bad:
        log.ok(f"full regression PASSES")
        return True
    log.fail(f"{len(bad)} failing result(s) "
          f"(may include unrelated entries)")
    return False
