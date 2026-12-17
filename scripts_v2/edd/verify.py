"""Verification blocks: a gap test must FAIL on alforce and its Fortran
reference must build/run; full-regression gate after a fix.

All verification goes through the v2 runner (scripts_v2/test.py semantics:
FAIL/DIFF/TIMEOUT → non-zero exit), never through ad-hoc scripts.
"""


import re
import subprocess
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import count, runner, store
from .config import PROJECT_ROOT
from alcorpora.verify import log
from alcorpora.verify.log import Action

_STATS_SINK: ContextVar[dict[str, int] | None] = ContextVar(
    'alforce_verify_stats', default=None,
)
_PYTEST_STAT_RE = re.compile(
    r'\b(\d+)\s+(passed|failed|errors?|skipped|xfailed|xpassed)\b',
)
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*m')


@contextmanager
def capture_stats():
    """Capture structured verification counts from verify helpers in this context."""
    bucket: dict[str, int] = {}
    token = _STATS_SINK.set(bucket)
    try:
        yield bucket
    finally:
        _STATS_SINK.reset(token)


def _record_stats(stats: dict[str, int]) -> None:
    sink = _STATS_SINK.get()
    if sink is not None:
        sink.clear()
        sink.update(stats)


def summarize_results(results) -> dict[str, int]:
    """Compute structured pass/fail/skip/case totals from runner RunResults."""
    n_total = len(results)
    n_pass = sum(1 for r in results if getattr(r, 'status', None) == runner.PASS)
    n_skip = sum(1 for r in results if getattr(r, 'status', None) == runner.SKIP)
    n_fail = n_total - n_pass - n_skip
    n_cases = len({getattr(r, 'test', '') for r in results if getattr(r, 'test', '')})
    return {
        'n_total': n_total,
        'n_pass': n_pass,
        'n_fail': n_fail,
        'n_skip': n_skip,
        'n_cases': n_cases,
    }


def _parse_pytest_counts(output: str, ok: bool) -> dict[str, int]:
    """Extract test counts from pytest's summary line, with 1-case fallback."""
    clean = _ANSI_RE.sub('', output or '')
    for line in reversed(clean.splitlines()):
        matches = _PYTEST_STAT_RE.findall(line)
        if not matches:
            continue
        counts: dict[str, int] = {}
        for num_s, kind in matches:
            counts[kind] = counts.get(kind, 0) + int(num_s)
        n_pass = counts.get('passed', 0) + counts.get('xpassed', 0)
        n_fail = counts.get('failed', 0) + counts.get('error', 0) + counts.get('errors', 0)
        n_skip = counts.get('skipped', 0) + counts.get('xfailed', 0)
        n_total = n_pass + n_fail + n_skip
        if n_total > 0:
            return {
                'n_total': n_total,
                'n_pass': n_pass,
                'n_fail': n_fail,
                'n_skip': n_skip,
                'n_cases': n_total,
            }
    return {
        'n_total': 1,
        'n_pass': 1 if ok else 0,
        'n_fail': 0 if ok else 1,
        'n_skip': 0,
        'n_cases': 1,
    }


def _run_all(*args, **kwargs):
    """The regression gate's test run — the SAME entry `test.py run` uses.

    ``runner.run_all`` dispatches the two kinds itself: a unit test is run by
    pytest in-process (never cached), and everything else goes to the
    CMake-native flow (scripts_v2/flow).  Routing through the runner — not
    calling flow directly — is what keeps this gate honest: the tests that
    exercise it patch ``runner.run_all`` to inject results, so a direct call
    would make those patches inert and silently run a real build instead.

    Held under the same build lock as the CLI: an edd/tdd gate builds the same
    ``build_test_v2_*`` tree, so it must not run while another writer does.
    Re-entrant (lock.acquire is a no-op when this process already holds it), so
    a gate that somehow nests inside another holder is fine; a different
    process is refused, loudly.
    """
    from . import lock
    try:
        lock.acquire()
    except lock.Busy as e:
        log.action(str(e), action=Action.ERROR)
        raise
    try:
        return runner.run_all(*args, **kwargs)
    finally:
        lock.release()


def _fortran_build_failure_diagnosis() -> None:
    """Print the compiler error from the active build logs so the extractor
    sees WHY the Fortran reference cannot build (e.g. a ``/*`` in a
    fixed-form comment tripping ``gfortran -cpp`` — "unterminated
    comment").  Without this, a FORTRAN_BUILD_FAIL rejection is a dead end
    and the case gets blindly re-extracted with the same defect."""
    found = False
    for build_dir in sorted(PROJECT_ROOT.glob('build_test_v2_*')):
        logf = build_dir / 'cmake_build.log'
        if not logf.is_file():
            continue
        found = True
        errs = [ln.rstrip() for ln in logf.read_text(errors='replace')
                .splitlines()
                if ('error' in ln.lower() or 'FAILED' in ln.upper()
                    or 'unterminated' in ln.lower())]
        if errs:
            log.action(f"Fortran build log ({build_dir.name}):",
                       action=Action.FAIL)
            for ln in errs[-8:]:
                log.raw(f"    | {ln}")
    if not found:
        log.action("no active build log found under build_test_v2_*/",
                   action=Action.FAIL)


def verify_test_fails(test_name: str, fc: str | None = None,
                      int8: int | None = None) -> bool:
    """True if alforce FAILs on *test_name* (the gap test reproduces the bug).

    A passing test is invalid — the TDD fix must make it green.  A test
    whose FORTRAN reference fails to build is invalid too: the gap must be
    reproducible on a WORKING Fortran baseline (FORTRAN_BUILD_FAIL means
    the case itself is broken — alforce never got a reference to compare
    against, so "alforce failed" would be a false positive).
    """
    log.action(f"run {test_name} ...", action=Action.INFO)
    results = _run_all([test_name], fc=fc, int8=int8)
    if any(getattr(r, 'status', '') == runner.FORTRAN_BUILD_FAIL
           for r in results):
        log.action(f"{test_name} FORTRAN build failed — invalid test case",
                   action=Action.FAIL)
        _fortran_build_failure_diagnosis()
        return False
    bad = {runner.NOT_FOUND, runner.BUILD_FAIL, runner.CONVERT_FAIL,
           runner.CPP_BUILD_FAIL, runner.DIFF, runner.TIMEOUT}
    failed = any(r.status in bad for r in results)
    if failed:
        log.action(f"alforce FAILs on {test_name} (expected)",
                   action=Action.OK)
    else:
        log.action(f"alforce PASSES on {test_name} — invalid test case",
                   action=Action.FAIL)
    return failed


def verify_unit_test_fails(test_file: Path) -> bool:
    """True if ``pytest <test_file>`` FAILS (expected for a gap unit test)."""
    log.action(f"pytest {test_file.name} ...", action=Action.INFO)
    vr = subprocess.run([sys.executable, '-m', 'pytest', str(test_file),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    _record_stats(_parse_pytest_counts(vout, vr.returncode == 0))
    for line in vout.splitlines()[-12:]:
        log.raw(f"      | {line}")
    if vr.returncode != 0:
        log.action(f"unit test {test_file.name} FAILs (expected)",
                   action=Action.OK)
        return True
    log.action(f"unit test {test_file.name} PASSES — invalid test case",
               action=Action.FAIL)
    return False


def verify_unit_test_passes(test_file: Path) -> bool:
    """True if ``pytest <test_file>`` PASSES (post-fix regression gate)."""
    log.action(f"pytest {test_file.name} ...", action=Action.INFO)
    vr = subprocess.run([sys.executable, '-m', 'pytest', str(test_file),
                         '-q', '-p', 'no:cacheprovider', '--no-cov'],
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    _record_stats(_parse_pytest_counts(vout, vr.returncode == 0))
    for line in vout.splitlines()[-12:]:
        log.raw(f"      | {line}")
    if vr.returncode == 0:
        log.action(f"unit test {test_file.name} PASSES", action=Action.OK)
        return True
    log.action(f"unit test {test_file.name} still FAILS — fix incomplete",
               action=Action.FAIL)
    return False


def verify_test_passes_fortran(test_name: str) -> bool:
    """True if the Fortran reference executable exists, or a cached .txt
    proves Fortran already built and ran successfully.

    Only the *active* v2 build dirs are consulted: a leftover executable
    under a stale ``build_test*`` (v1) dir would otherwise pass the check
    even though it is not a current build product (audit 7.2.3).  The
    cached-output fallback (a non-empty ``.txt`` proves Fortran once
    built and ran) is kept — the diff gate itself uses that cache.
    """
    for build_dir in sorted(PROJECT_ROOT.glob('build_test_v2_*')):
        if not build_dir.is_dir():
            continue
        for fc in ('ifort', 'gfortran'):
            exe = build_dir / 'gen' / test_name \
                / f'f2c_{test_name}_{runner.compiler_short(fc)}'
            if exe.exists():
                log.action(f"Fortran binary found for {test_name} "
                           f"({build_dir.name}/{fc})", action=Action.OK)
                return True
    for txt in sorted(runner.CACHE_DIR.glob(f'{test_name}_*.txt')):
        if txt.stat().st_size > 0:
            log.action(f"Fortran cached output found for {test_name} "
                       f"({txt.name})", action=Action.OK)
            return True
    log.action(f"Fortran binary NOT found for {test_name}",
               action=Action.FAIL)
    return False


def verify_regression(entry, jobs: int | None = None) -> bool:
    """Run the entry's test on all 4 configs; True when every NON-BLACKLISTED
    config PASSes.

    A blacklisted config is SKIPped by the runner unconditionally — it can
    never be fixed by src/ and must not fail the verification (otherwise a
    test blacklisted on one compiler could never be accepted, the sizeRev
    death loop).  The remaining non-blacklisted configs are judged strictly:
    a fix is accepted only when they all PASS.
    """
    test = entry.test or entry.id
    log.action(f"run {test} (all 4 configs) ...", action=Action.INFO)
    results = _run_all([test], jobs=jobs)
    # Configs whose compiler's blacklist group lists this test are SKIPped
    # by the runner and carry no signal — exclude them from the verdict.
    # load_blacklist already merges common into both compiler groups.
    blacklist = runner.load_blacklist() or {}
    bl_gfortran = blacklist.get('gfortran', set())
    bl_ifort = blacklist.get('ifort', set())
    bl_i4 = blacklist.get('i4', set())
    bl_i8 = blacklist.get('i8', set())
    relevant = [r for r in results
                if not (r.fc == 'gfortran' and test in bl_gfortran)
                and not (r.fc == 'ifort' and test in bl_ifort)
                and not (not r.int8 and test in bl_i4)
                and not (r.int8 and test in bl_i8)]
    ok = all(r.status == runner.PASS for r in relevant)
    _record_stats(summarize_results(results))
    log.raw(f"    {count.test_summary(results)}")
    if ok:
        log.action(f"{test} PASSES on all relevant configs", action=Action.OK)
    else:
        log.action(f"{test} still failing", action=Action.FAIL)
    return ok


def run_full_regression(jobs: int | None = None, todo_path: Path | None = None,
                        stop_after_config=None) -> bool:
    """Run the FULL suite on all 4 configs and reconcile the todo table.

    This is deliberately a side-effect-only step: it runs every test, then
    lets ``sync_todo_v2_from_results`` move entries between open/done per the
    actual outcome — PASS on all configs → done, any failing config → stays
    open.  No pass/fail judgement is made here; the caller reads the entry's
    post-sync status from the todo table to decide whether the fix is accepted.
    A fix that failed simply stays open and is picked up again on the next
    loop.

    ``stop_after_config`` — optional ``(results) -> bool`` asked after the unit
    tests and after each configuration; a true answer ends the run early
    (the gate has already seen what it needs to reject the fix).  The todo
    table is then merged incrementally — an unrun configuration has no result
    and must not be read as a pass — and ``False`` is returned.  ``True`` means
    every configuration ran.
    """
    log.action("full suite (all tests × 4 configs) ...", action=Action.INFO)
    stopped_early = False
    run_kw: dict = {}
    if stop_after_config is not None:
        def _stop(cfg_results) -> bool:
            nonlocal stopped_early
            if stop_after_config(cfg_results):
                stopped_early = True
                log.action("fail-fast: stopping the full regression at the "
                           "first configuration that already rejects the fix",
                           action=Action.WARN)
            return stopped_early
        run_kw['stop_after_config'] = _stop
    results = _run_all(None, jobs=jobs, **run_kw)
    _record_stats(summarize_results(results))
    if stopped_early:
        sync_todo_v2_incremental(results, todo_path=todo_path)
    else:
        sync_todo_v2_from_results(results, todo_path=todo_path)
    log.raw(f"    {count.test_summary(results)}")
    return not stopped_early


def sync_todo_v2_from_results(results, todo_path: Path | None = None) -> None:
    """Reconcile the todo table with the latest full-suite results.

    Entries that PASS on every config move to done; entries with any
    failing config stay open; blacklisted tests are marked skip.  Called
    after every full regression so an entry that just turned green is
    reflected in todo_v2 immediately — the next loop never re-dispatches
    a fixed stem.  Used by the TDD full-regression gate
    (:func:`run_full_regression`) — a full-suite rebuild of the table;
    ``test.py run`` uses the incremental sync instead.
    """
    from . import todo_v2
    todo_path = todo_path or store.db_path_for_repo(PROJECT_ROOT)
    entries = todo_v2.parse(todo_path)
    known = {t: runner.classify_test(t) for t in runner.discover_tests()}
    # Only the common group marks a test unfixable on EVERY config — a
    # test blacklisted on one compiler but genuinely failing on another is
    # judged by its real results, never wholesale-skipped.
    bl_common = (runner.load_blacklist() or {}).get('common', set())
    entries = todo_v2.sync_with_results(entries, results, known, bl_common)
    todo_v2.write(todo_path, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    log.action(f"Todo table synced — {n_open} open entries",
               action=Action.INFO)


def sync_todo_v2_incremental(results, todo_path: Path | None = None) -> None:
    """Merge a partial run's results into the todo table (per-config progress).

    Called after every ``test.py run`` (single config or partial set).  A
    PASS removes that config from the entry's remaining ``configs``; when
    ``configs`` empties the entry moves to ``done``.  Entries not touched
    by this run are left as-is, so running the four configs one at a time
    advances each test until the last config PASS flips it to done.
    """
    from . import todo_v2
    todo_path = todo_path or store.db_path_for_repo(PROJECT_ROOT)
    entries = todo_v2.parse(todo_path)
    known = {t: runner.classify_test(t) for t in runner.discover_tests()}
    bl_common = (runner.load_blacklist() or {}).get('common', set())
    entries = todo_v2.apply_incremental_results(entries, results, known, bl_common)
    todo_v2.write(todo_path, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    log.action(f"Incremental todo sync — {n_open} open entries",
               action=Action.INFO)
