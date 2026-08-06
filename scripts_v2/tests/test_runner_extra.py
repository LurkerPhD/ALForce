"""Tests for runner helpers: aggregation, fingerprints, cache loading."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


def _r(test, status, config='i8_gfortran'):
    fc = config.split('_', 1)[1]
    return runner.RunResult(test, fc, config.startswith('i8'), status)


def test_aggregate_failures_groups_and_ranks():
    results = [
        _r('a', runner.PASS),
        _r('b', runner.DIFF, 'i4_gfortran'),
        _r('b', runner.BUILD_FAIL, 'i8_gfortran'),  # worse rank wins
        _r('c', runner.TIMEOUT, 'i4_ifort'),
        _r('c', runner.PASS, 'i8_ifort'),
        _r('d', runner.SKIP),
    ]
    agg = runner.aggregate_failures(results)
    assert set(agg) == {'b', 'c'}
    assert agg['b']['fail_type'] == runner.BUILD_FAIL
    assert agg['b']['configs'] == ['i4_gfortran', 'i8_gfortran']
    assert agg['b']['kind'] == runner.classify_test('b')
    assert agg['c']['fail_type'] == runner.TIMEOUT


def test_fingerprint_changes_with_src_mtime(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    src_dir = tmp_path / 'src'
    src_dir.mkdir()
    f = src_dir / 'a.py'
    f.write_text('x')
    fp1 = runner._fingerprint('2int')
    import os
    os.utime(f, (1, 1))
    fp2 = runner._fingerprint('2int')
    assert fp1 != fp2


def test_load_cached_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_stale_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint', lambda t: 'old')
    p = tmp_path / 'x_i4_gfortran.json'
    p.write_text(json.dumps({'fingerprint': 'new', 'status': 'PASS'}))
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint', lambda t: 'same')
    p = tmp_path / 'x_i4_gfortran.json'
    p.write_text(json.dumps({'fingerprint': 'same', 'status': 'PASS',
                             'test': 'x', 'fc': 'gfortran', 'int8': False}))
    r = runner._load_cached('x', 'gfortran', False)
    assert r is not None and r.status == 'PASS'


def test_runresult_config():
    r = runner.RunResult('t', 'gfortran', True, 'PASS')
    assert r.config == 'i8_gfortran'


def test_classify_unit_dispatch(monkeypatch):
    # unit tests never reach run_config: discover includes them, and the
    # per-config runner is shielded via KIND_UNIT.
    unit = [t for t in runner.discover_tests()
            if runner.classify_test(t) == runner.KIND_UNIT]
    assert unit
