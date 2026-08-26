"""Unit tests for Q4: conditional purge + configure-skip fingerprint.

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test  # noqa: E402  (scripts_v2/test.py — purge_build_dirs etc.)


def test_test_list_changed_missing_snapshot(tmp_path):
    """A build dir with no snapshot is treated as stale (must rebuild)."""
    assert test._test_list_changed(tmp_path / 'bd', ['a', 'b'])


def test_test_list_changed_same_set(tmp_path):
    bd = tmp_path / 'bd'
    bd.mkdir()
    (bd / test._TEST_LIST_SNAPSHOT).write_text('a\nb\n', encoding='utf-8')
    assert not test._test_list_changed(bd, ['a', 'b'])
    assert not test._test_list_changed(bd, ['b', 'a'])  # order-insensitive


def test_test_list_changed_diff_set(tmp_path):
    bd = tmp_path / 'bd'
    bd.mkdir()
    (bd / test._TEST_LIST_SNAPSHOT).write_text('a\nb\n', encoding='utf-8')
    assert test._test_list_changed(bd, ['a'])  # removed test
    assert test._test_list_changed(bd, ['a', 'b', 'c'])  # added test


# ── M2: parallel config execution (_run_configs) ──────────────
# The 4 configs run in separate worker processes; the result order must
# match the serial (config-order) output and on_result must see every
# result exactly once.

def test_run_configs_single_config(monkeypatch):
    """One config → runs in-process (no pool), results passed through."""
    from edd import runner
    calls = []
    monkeypatch.setattr(runner, '_run_config_worker',
                        lambda cfg, t, j, m, c: calls.append(cfg) or [('r', cfg)])
    out = runner._run_configs([('gfortran', False)], ['a'], jobs=None,
                              mode='release', cc='g++')
    assert calls == [('gfortran', False)]
    assert len(out) == 1


# ── module-level mock workers (picklable for ProcessPool) ─────
def _fake_worker_ordered(cfg, tests, jobs_per, mode, cc):
    return [('r', cfg)] * 2


def _fake_worker_jobs(cfg, tests, jobs_per, mode, cc):
    _fake_worker_jobs.seen.append(jobs_per)
    return [('r', cfg)]


def _fake_worker_calls(cfg, tests, jobs_per, mode, cc):
    _fake_worker_calls.seen.append(cfg)
    return [('r', cfg)]


def test_run_configs_multi_config_parallel_and_ordered(monkeypatch):
    """4 configs → 4 workers; order preserved; on_result sees all.

    A ThreadPoolExecutor is injected as the pool so the module-level
    monkeypatched worker is visible in-process (ProcessPool workers are
    fresh processes that re-import the module and ignore the patch).
    """
    from concurrent.futures import ThreadPoolExecutor
    from edd import runner
    configs = [('ifort', False), ('gfortran', False),
               ('ifort', True), ('gfortran', True)]
    monkeypatch.setattr(runner, '_run_config_worker', _fake_worker_ordered)
    got_on_result = []
    out = runner._run_configs(configs, ['a'], jobs=8, mode='release',
                              cc='g++', on_result=got_on_result.append,
                              _executor=ThreadPoolExecutor)
    assert len(out) == 8
    # order: config order, then within-config order (each worker emits 2)
    assert [o[1] for o in out] == [c for c in configs for _ in range(2)]
    assert len(got_on_result) == 8


def test_run_configs_splits_jobs_across_configs(monkeypatch):
    """jobs=8 over 4 configs → jobs_per=2 (not 8 per worker)."""
    from concurrent.futures import ThreadPoolExecutor
    from edd import runner
    _fake_worker_jobs.seen = []
    monkeypatch.setattr(runner, '_run_config_worker', _fake_worker_jobs)
    runner._run_configs([('ifort', False), ('gfortran', False),
                         ('ifort', True), ('gfortran', True)],
                        ['a'], jobs=8, mode='release', cc='g++',
                        _executor=ThreadPoolExecutor)
    assert sorted(_fake_worker_jobs.seen) == [2, 2, 2, 2]
