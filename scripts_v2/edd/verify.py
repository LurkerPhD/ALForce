"""Verification blocks: a gap test must FAIL on alforce and its Fortran
reference must build/run; full-regression gate after a fix.

All verification goes through the v2 runner (scripts_v2/test.py semantics:
FAIL/DIFF/TIMEOUT → non-zero exit), never through ad-hoc scripts.
"""


import inspect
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


def _parse_pytest_counts(output: str, ok: bool) -> dict:
    """Extract test counts from pytest's summary line, distinguishing failures and errors."""
    clean = _ANSI_RE.sub('', output or '')
    for line in reversed(clean.splitlines()):
        matches = _PYTEST_STAT_RE.findall(line)
        if not matches:
            continue
        counts: dict[str, int] = {}
        for num_s, kind in matches:
            counts[kind] = counts.get(kind, 0) + int(num_s)
        n_pass = counts.get('passed', 0) + counts.get('xpassed', 0)
        n_failed = counts.get('failed', 0)
        n_error = counts.get('error', 0) + counts.get('errors', 0)
        n_fail = n_failed + n_error
        n_skip = counts.get('skipped', 0) + counts.get('xfailed', 0)
        n_total = n_pass + n_fail + n_skip
        if n_total > 0:
            return {
                'n_total': n_total,
                'n_pass': n_pass,
                'n_fail': n_fail,
                'n_failed': n_failed,
                'n_error': n_error,
                'n_skip': n_skip,
                'n_cases': n_total,
                'parsed': True,
            }
    return {
        'n_total': 1,
        'n_pass': 1 if ok else 0,
        'n_fail': 0 if ok else 1,
        'n_failed': 0,
        'n_error': 0 if ok else 1,
        'n_skip': 0,
        'n_cases': 1,
        'parsed': False,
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


CANONICAL_BUILD_CONFIGS = frozenset({
    'i4_gfortran', 'i8_gfortran', 'i4_ifort', 'i8_ifort',
})


def expected_build_configs() -> set[str]:
    """Return all four canonical build configurations required by repository policy."""
    return set(CANONICAL_BUILD_CONFIGS)


def verify_test_fails(
    test_name: str,
    fc: str | None = None,
    int8: int | None = None,
    failed_configs: list[tuple[str, bool]] | None = None,
) -> bool:
    """True if alforce FAILs on *test_name* (the gap test reproduces the bug).

    Rejects FORTRAN_BUILD_FAIL, infrastructure failures (``__infra__:*``),
    NOT_FOUND, and passes/empty results so only real target failures qualify.
    When *failed_configs* is provided, appends unique ``(fc, int8)`` pairs
    for each failing target result.
    """
    log.action(f"run {test_name} ...", action=Action.INFO)
    results = _run_all([test_name], fc=fc, int8=int8)
    infra = [r for r in results if str(getattr(r, 'test', '')).startswith('__infra__:')]
    if infra:
        log.action(f"{test_name} hit runner infrastructure failure — invalid repro",
                   action=Action.FAIL)
        return False
    target_results = [r for r in results if getattr(r, 'test', test_name) == test_name]
    if not target_results:
        log.action(f"{test_name} produced no target results — invalid test case",
                   action=Action.FAIL)
        return False
    if any(getattr(r, 'status', '') == runner.FORTRAN_BUILD_FAIL
           for r in target_results):
        log.action(f"{test_name} FORTRAN build failed — invalid test case",
                   action=Action.FAIL)
        _fortran_build_failure_diagnosis()
        return False
    bad = {runner.BUILD_FAIL, runner.CONVERT_FAIL,
           runner.CPP_BUILD_FAIL, runner.DIFF, runner.TIMEOUT}
    failing = [r for r in target_results if r.status in bad]
    if failed_configs is not None:
        seen = set(failed_configs)
        for r in failing:
            pair = (str(getattr(r, 'fc', '')), bool(getattr(r, 'int8', False)))
            if pair[0] and pair not in seen:
                seen.add(pair)
                failed_configs.append(pair)
    failed = bool(failing)
    if failed:
        log.action(f"alforce FAILs on {test_name} (expected)",
                   action=Action.OK)
    else:
        log.action(f"alforce PASSES or NOT_FOUND on {test_name} — invalid test case",
                   action=Action.FAIL)
    return failed


def _pytest_unit_cmd(test_file: Path) -> list[str]:
    """Build a standalone pytest command that disables pytest-cov when installed."""
    import importlib.util
    cmd = [sys.executable, '-m', 'pytest', str(test_file),
           '-q', '-p', 'no:cacheprovider']
    if importlib.util.find_spec('pytest_cov') is not None:
        cmd.append('--no-cov')
    return cmd


def verify_unit_test_fails(test_file: Path) -> bool:
    """True if ``pytest <test_file>`` executed tests with assertion failures and zero errors."""
    log.action(f"pytest {test_file.name} ...", action=Action.INFO)
    vr = subprocess.run(_pytest_unit_cmd(test_file),
                        capture_output=True, text=True, cwd=PROJECT_ROOT,
                        timeout=180)
    vout = (vr.stdout or '') + (vr.stderr or '')
    counts = _parse_pytest_counts(vout, vr.returncode == 0)
    _record_stats(counts)
    for line in vout.splitlines()[-12:]:
        log.raw(f"      | {line}")
    if (vr.returncode == 1
            and counts.get('parsed')
            and int(counts.get('n_failed', 0)) > 0
            and int(counts.get('n_error', 0)) == 0):
        log.action(f"unit test {test_file.name} FAILs (expected)",
                   action=Action.OK)
        return True
    if vr.returncode != 0:
        log.action(
            f"unit test {test_file.name} exited {vr.returncode} without an assertion failure "
            f"(collection/fixture/usage error — invalid repro)",
            action=Action.FAIL,
        )
        return False
    log.action(f"unit test {test_file.name} PASSES — invalid test case",
               action=Action.FAIL)
    return False


def verify_unit_test_passes(test_file: Path) -> bool:
    """True if ``pytest <test_file>`` PASSES (post-fix regression gate)."""
    log.action(f"pytest {test_file.name} ...", action=Action.INFO)
    vr = subprocess.run(_pytest_unit_cmd(test_file),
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


def verify_test_passes_fortran(test_name: str, fc: str | None = None,
                               int8: int | None = None) -> bool:
    """True if the Fortran reference executable exists, or a matching cached .txt exists.

    When *fc* or *int8* is specified, only matching configuration directories
    or cache files satisfy the check.
    """
    fcs = (runner.compiler_short(fc),) if fc else ('ifort', 'gfortran')
    widths = (('i8' if int8 else 'i4'),) if int8 is not None else ('i4', 'i8')
    for w in widths:
        for fc_short in fcs:
            for build_dir in sorted(PROJECT_ROOT.glob(f'build_test_v2_{w}_{fc_short}*')):
                if not build_dir.is_dir():
                    continue
                exe = build_dir / 'gen' / test_name / f'f2c_{test_name}_{fc_short}'
                if exe.exists():
                    log.action(f"Fortran binary found for {test_name} "
                               f"({build_dir.name}/{fc_short})", action=Action.OK)
                    return True
    for txt in sorted(runner.CACHE_DIR.glob(f'{test_name}_*.txt')):
        if fc and runner.compiler_short(fc) not in txt.name:
            continue
        if int8 is not None and (('i8' if int8 else 'i4') not in txt.name):
            continue
        if txt.stat().st_size > 0:
            log.action(f"Fortran cached output found for {test_name} "
                       f"({txt.name})", action=Action.OK)
            return True
    log.action(f"Fortran binary NOT found for {test_name}",
               action=Action.FAIL)
    return False


def verify_regression(entry, jobs: int | None = None) -> bool:
    """Run the entry's test on all 4 configs; True when every NON-BLACKLISTED
    config runs and PASSes.
    """
    test = entry.test or entry.id
    log.action(f"run {test} (all 4 configs) ...", action=Action.INFO)
    results = _run_all([test], jobs=jobs)
    if not results:
        log.action(f"{test} produced no results — failing verification", action=Action.FAIL)
        return False
    blacklist = runner.load_blacklist() or {}
    bl_gfortran = blacklist.get('gfortran', set())
    bl_ifort = blacklist.get('ifort', set())
    bl_i4 = blacklist.get('i4', set())
    bl_i8 = blacklist.get('i8', set())
    bl_common = blacklist.get('common', set())
    relevant = [r for r in results
                if not (r.status == runner.SKIP
                        and getattr(r, 'detail', '') == runner.NOT_APPLICABLE_DETAIL)
                and not (r.fc == 'gfortran' and test in bl_gfortran)
                and not (r.fc == 'ifort' and test in bl_ifort)
                and not (not r.int8 and test in bl_i4)
                and not (r.int8 and test in bl_i8)
                and test not in bl_common]
    if not relevant:
        # Vacuously True only when every config was explicitly skipped via blacklist.
        all_blacklisted = all(r.status == runner.SKIP for r in results)
        _record_stats(summarize_results(results))
        return all_blacklisted and test in (bl_common | bl_gfortran | bl_ifort | bl_i4 | bl_i8)
    expected_cfgs = expected_build_configs() | set(getattr(entry, 'configs', ()) or ())
    present_cfgs = {getattr(r, 'config', '') for r in results}
    missing_cfgs = []
    for cfg in sorted(expected_cfgs):
        if cfg in present_cfgs:
            continue
        w, _, fc_name = cfg.partition('_')
        if (
            test in bl_common
            or (fc_name == 'gfortran' and test in bl_gfortran)
            or (fc_name == 'ifort' and test in bl_ifort)
            or (w == 'i4' and test in bl_i4)
            or (w == 'i8' and test in bl_i8)
        ):
            continue
        missing_cfgs.append(cfg)
    ok = (not missing_cfgs) and all(r.status == runner.PASS for r in relevant)
    _record_stats(summarize_results(results))
    log.raw(f"    {count.test_summary(results)}")
    if missing_cfgs:
        log.action(f"{test} missing expected config(s): {missing_cfgs}", action=Action.FAIL)
    elif ok:
        log.action(f"{test} PASSES on all relevant configs", action=Action.OK)
    else:
        log.action(f"{test} still failing", action=Action.FAIL)
    return ok


def run_full_regression(jobs: int | None = None, todo_path: Path | None = None,
                        stop_after_config=None,
                        keep_open_ids: set[str] | None = None,
                        expected_configs: set[str] | None = None,
                        passed_ids: set[str] | None = None) -> bool:
    """Run the FULL suite on all 4 configs and reconcile the todo table."""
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
        inc_sig = inspect.signature(sync_todo_v2_incremental)
        if 'keep_open_ids' in inc_sig.parameters and keep_open_ids is not None:
            sync_todo_v2_incremental(results, todo_path=todo_path, keep_open_ids=keep_open_ids)
        else:
            sync_todo_v2_incremental(results, todo_path=todo_path)
    else:
        sig = inspect.signature(sync_todo_v2_from_results)
        sync_kw: dict = {'todo_path': todo_path}
        for pname, pval in (
            ('keep_open_ids', keep_open_ids),
            ('expected_configs', expected_configs),
            ('passed_ids', passed_ids),
        ):
            if pname in sig.parameters:
                sync_kw[pname] = pval
        sync_todo_v2_from_results(results, **sync_kw)
    log.raw(f"    {count.test_summary(results)}")
    return not stopped_early


def sync_todo_v2_from_results(results, todo_path: Path | None = None,
                              keep_open_ids: set[str] | None = None,
                              expected_configs: set[str] | None = None,
                              passed_ids: set[str] | None = None) -> None:
    """Reconcile the todo table with the latest full-suite results."""
    from . import todo_v2
    todo_path = todo_path or store.db_path_for_repo(PROJECT_ROOT)
    known = {t: runner.classify_test(t) for t in runner.discover_tests()}
    bl = runner.load_blacklist() or {}
    bl_common = bl.get('common', set())
    with store.get_store(todo_path).tx():
        entries = todo_v2.parse(todo_path)
        entries = todo_v2.sync_with_results(
            entries,
            results,
            known,
            bl_common,
            expected_configs=expected_configs,
            keep_open_ids=keep_open_ids,
            blacklist_by_group=bl,
            passed_ids=passed_ids,
        )
        todo_v2.write(todo_path, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    log.action(f"Todo table synced — {n_open} open entries",
               action=Action.INFO)


def sync_todo_v2_incremental(results, todo_path: Path | None = None,
                             keep_open_ids: set[str] | None = None) -> None:
    """Merge a partial run's results into the todo table (per-config progress).

    Called after every ``test.py run`` (single config or partial set).  A
    PASS removes that config from the entry's remaining ``configs``; when
    ``configs`` empties the entry moves to ``done``.  Entries not touched
    by this run are left as-is, so running the four configs one at a time
    advances each test until the last config PASS flips it to done.
    """
    from . import todo_v2
    todo_path = todo_path or store.db_path_for_repo(PROJECT_ROOT)
    known = {t: runner.classify_test(t) for t in runner.discover_tests()}
    bl_common = (runner.load_blacklist() or {}).get('common', set())
    with store.get_store(todo_path).tx():
        entries = todo_v2.parse(todo_path)
        entries = todo_v2.apply_incremental_results(
            entries, results, known, bl_common, keep_open_ids=keep_open_ids,
        )
        todo_v2.write(todo_path, entries)
    n_open = sum(1 for e in entries if e.status == 'open')
    log.action(f"Incremental todo sync — {n_open} open entries",
               action=Action.INFO)
