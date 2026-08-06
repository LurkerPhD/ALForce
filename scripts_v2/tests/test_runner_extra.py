"""Tests for runner helpers: aggregation, content fingerprints, cache
loading.  The fingerprint semantics:

- e2e tests: content md5 of the test source + generated artifact set
  (build_dir/gen/<name>/*.cpp|h) + runtime headers + compiler id — an
  src/ change that leaves the .cpp set bit-identical is redundant and the
  cached result stays valid; missing artifacts always miss the cache.
- unit / convert_only tests: conservative (test source content + src/ mtime).
"""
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


# ── content fingerprints ─────────────────────────────────────
def _mk_e2e_env(tmp_path, monkeypatch):
    """Scratch project with a real e2e test source and generated .cpp set.

    runner.TEST_DIR and friends are bound at import time, so all of them
    are re-pointed at the scratch tree."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CONVERT_DIR', runner.TEST_DIR / 'e2e_convert_only')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h1')
    tests = runner.SINGLE_DIR
    tests.mkdir(parents=True)
    (tests / '2int.f').write_text('program p\nend')
    gd = tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / '2int'
    gd.mkdir(parents=True)
    (gd / '2int.cpp').write_text('// cpp v1')
    (gd / '2int.h').write_text('// h v1')
    # fresh module-level caches (compiler id, runtime fp)
    runner._COMPILER_ID = None
    runner._RUNTIME_FP = None
    return gd


def test_e2e_fingerprint_stable_across_touch(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    # touching the .cpp (content unchanged) must NOT invalidate the cache
    (tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / '2int' / '2int.cpp').touch()
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 == fp2


def test_e2e_fingerprint_insensitive_to_src_mtime(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    # src/ .py mtime changes alone (no artifact change) → redundant run
    (tmp_path / 'src' / 'passes' / 'x.py').parent.mkdir(parents=True)
    f = tmp_path / 'src' / 'passes' / 'x.py'
    f.write_text('x')
    import os
    os.utime(f, (1, 1))
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 == fp2  # the core new semantics: src mtime is not in the e2e fp


def test_e2e_fingerprint_changes_with_artifact_content(tmp_path, monkeypatch):
    gd = _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    (gd / '2int.cpp').write_text('// cpp v2 — changed by a src/ fix')
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 != fp2


def test_e2e_fingerprint_changes_with_test_source_content(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    (tmp_path / 'tests' / 'e2e_single' / '2int.f').write_text(
        'program p\n  print *, 1\nend')
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 != fp2


def test_e2e_fingerprint_changes_with_runtime_content(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    runner._RUNTIME_FP = None
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h2 — changed')
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 != fp2


def test_e2e_fingerprint_changes_with_compiler(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    fp1 = runner._fingerprint('2int', 'gfortran', False)
    runner._COMPILER_ID = 'different-compiler'
    fp2 = runner._fingerprint('2int', 'gfortran', False)
    assert fp1 != fp2


def test_e2e_missing_artifacts_never_matches(tmp_path, monkeypatch):
    _mk_e2e_env(tmp_path, monkeypatch)
    import shutil
    shutil.rmtree(tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / '2int')
    fp = runner._fingerprint('2int', 'gfortran', False)
    assert fp == 'MISSING-ARTIFACTS'
    # a saved cache with the marker can never be produced, so a load must miss
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path / 'results')
    (tmp_path / 'results').mkdir()
    (tmp_path / 'results' / '2int_i4_gfortran.json').write_text(json.dumps(
        {'fingerprint': 'MISSING-ARTIFACTS', 'status': 'PASS',
         'test': '2int', 'fc': 'gfortran', 'int8': False}))
    assert runner._load_cached('2int', 'gfortran', False) is None


def test_multi_file_artifact_set_any_cpp_changes_fp(tmp_path, monkeypatch):
    """Multi-file tests: the whole generated set is fingerprinted — a change
    in any of the .cpp files invalidates the cache."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CONVERT_DIR', runner.TEST_DIR / 'e2e_convert_only')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    (runner.MULTI_DIR / 'multi1').mkdir(parents=True)
    (runner.MULTI_DIR / 'multi1' / 'CMakeLists.txt').write_text('')
    (runner.MULTI_DIR / 'multi1' / 'main.f').write_text('x')
    gd = tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / 'multi1'
    gd.mkdir(parents=True)
    (gd / 'a.cpp').write_text('a1')
    (gd / 'b.cpp').write_text('b1')
    runner._COMPILER_ID = None
    runner._RUNTIME_FP = None
    fp1 = runner._fingerprint('multi1', 'gfortran', False)
    (gd / 'b.cpp').write_text('b2')
    fp2 = runner._fingerprint('multi1', 'gfortran', False)
    assert fp1 != fp2


def test_multi_file_fp_changes_on_any_source_incl_unconverted(tmp_path, monkeypatch):
    """A multi-file test's fingerprint must change when ANY of its Fortran
    sources changes — including sources NOT in f2c_convert.txt (they still
    feed the Fortran reference executable).  Regression for the cache hole
    where only find_source's single first file was fingerprinted, so an
    unconverted .f edit left the cache hit on stale output."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CONVERT_DIR', runner.TEST_DIR / 'e2e_convert_only')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    (runner.MULTI_DIR / 'multi1').mkdir(parents=True)
    (runner.MULTI_DIR / 'multi1' / 'CMakeLists.txt').write_text('')
    (runner.MULTI_DIR / 'multi1' / 'f2c_convert.txt').write_text('main.f\n')
    (runner.MULTI_DIR / 'multi1' / 'main.f').write_text('x')
    (runner.MULTI_DIR / 'multi1' / 'sub.f').write_text('y')  # NOT converted
    gd = tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / 'multi1'
    gd.mkdir(parents=True)
    (gd / 'main.cpp').write_text('a1')
    runner._COMPILER_ID = None
    runner._RUNTIME_FP = None
    fp1 = runner._fingerprint('multi1', 'gfortran', False)
    # Only the unconverted source changes — generated artifacts untouched.
    (runner.MULTI_DIR / 'multi1' / 'sub.f').write_text('z')
    fp2 = runner._fingerprint('multi1', 'gfortran', False)
    assert fp1 != fp2


def test_convert_only_fingerprint_conservative(tmp_path, monkeypatch):
    """convert_only has no runnable artifacts: src/ mtime changes DO
    invalidate it (outcome decided by the transpiler itself)."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CONVERT_DIR', runner.TEST_DIR / 'e2e_convert_only')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'passes').mkdir(parents=True)
    runner.CONVERT_DIR.mkdir(parents=True)
    (runner.CONVERT_DIR / 'gap_x.f').write_text('x')
    import os
    f = tmp_path / 'src' / 'passes' / 'x.py'
    f.write_text('x')
    runner._COMPILER_ID = None
    runner._RUNTIME_FP = None
    fp1 = runner._fingerprint('gap_x', 'gfortran', False)
    os.utime(f, (1, 1))
    fp2 = runner._fingerprint('gap_x', 'gfortran', False)
    assert fp1 != fp2


# ── cache loading ─────────────────────────────────────────────
def test_load_cached_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_stale_fingerprint(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'new')
    p = tmp_path / 'x_i4_gfortran.json'
    p.write_text(json.dumps({'fingerprint': 'old', 'status': 'PASS'}))
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_hit(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'same')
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


def test_custom_kind_classification():
    """Scenario tests (hand-written CMakeLists, own validation method) are
    classified as custom — standard multi-file tests keep e2e_multi."""
    assert runner.classify_test('multi_fallback') == runner.KIND_CUSTOM
    assert runner.classify_test('multi_survey') == runner.KIND_CUSTOM
    assert runner.classify_test('multi_fallback_subdir') == runner.KIND_E2E_MULTI
    assert runner.classify_test('2int') == runner.KIND_E2E_SINGLE


def test_save_results_only_persists_pass(tmp_path):
    """FAIL never produces a fingerprint — the cache holds only the last
    PASS; stale non-PASS cache files are removed."""
    monkeypatch = __import__('pytest').MonkeyPatch()
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint',
                        lambda t, fc, i8: f'fp-{t}-{fc}-{i8}')
    ok = runner.RunResult('a', 'gfortran', False, runner.PASS)
    bad = runner.RunResult('b', 'gfortran', False, runner.DIFF)
    # pre-existing stale FAIL cache for b
    (tmp_path / 'b_i4_gfortran.json').write_text(json.dumps(
        {'test': 'b', 'status': 'DIFF', 'fingerprint': 'old'}))
    runner.save_results([ok, bad], tmp_path)
    assert (tmp_path / 'a_i4_gfortran.json').exists()
    assert not (tmp_path / 'b_i4_gfortran.json').exists()  # FAIL not cached


def test_load_cached_rejects_non_pass_entries(tmp_path, monkeypatch):
    """Old FAIL cache entries (written by earlier versions) never match."""
    monkeypatch.setattr(runner, 'RESULTS_DIR', tmp_path)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'same')
    (tmp_path / 'x_i4_gfortran.json').write_text(json.dumps(
        {'fingerprint': 'same', 'status': 'DIFF', 'test': 'x',
         'fc': 'gfortran', 'int8': False}))
    assert runner._load_cached('x', 'gfortran', False) is None


def test_convert_error_extracts_excerpt(tmp_path):
    log = tmp_path / 'conv.log'
    log.write_text("""[1/1] cd ... gap_a82int
FAILED: gen/gap_a82int/gap_a82int.cpp
Traceback (most recent call last):
  File "pipeline.py", line 99, in <module>
TypeError: boom
""")
    d = runner._convert_error('gap_a82int', log)
    assert 'Traceback' in d and 'TypeError' in d and len(d) <= 230


def test_convert_error_empty_when_no_match(tmp_path):
    log = tmp_path / 'conv.log'
    log.write_text('nothing to convert\n')
    assert runner._convert_error('gap_x', log) == ''
    assert runner._convert_error('gap_x', tmp_path / 'missing.log') == ''
