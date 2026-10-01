"""Tests for runner helpers: aggregation, content fingerprints, cache
loading.  The fingerprint semantics:

- e2e tests: content md5 of the test source + generated artifact set
  (build_dir/gen/<name>/*.cpp|h) + runtime headers + compiler id — an
  src/ change that leaves the .cpp set bit-identical is redundant and the
  cached result stays valid; missing artifacts always miss the cache.
- unit / codegen_check tests: conservative (test source content + src/ mtime).
"""
import json
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402
from edd import progress  # noqa: E402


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


def test_aggregate_failures_stage_rank():
    """Stage failures rank worst-first along the convert → build → run
    chain: CONVERT_FAIL > CPP_BUILD_FAIL > FORTRAN_BUILD_FAIL > DIFF."""
    results = [
        _r('a', runner.FORTRAN_BUILD_FAIL, 'i4_gfortran'),
        _r('a', runner.CPP_BUILD_FAIL, 'i8_gfortran'),
        _r('a', runner.CONVERT_FAIL, 'i4_ifort'),
        _r('b', runner.DIFF, 'i4_gfortran'),
        _r('b', runner.FORTRAN_BUILD_FAIL, 'i8_gfortran'),
    ]
    agg = runner.aggregate_failures(results)
    assert agg['a']['fail_type'] == runner.CONVERT_FAIL
    assert agg['b']['fail_type'] == runner.FORTRAN_BUILD_FAIL


# ── content fingerprints ─────────────────────────────────────
def _mk_e2e_env(tmp_path, monkeypatch):
    """Scratch project with a real e2e test source and generated .cpp set.

    runner.TEST_DIR and friends are bound at import time, so all of them
    are re-pointed at the scratch tree."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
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
    # save_results must NOT cache a MISSING-ARTIFACTS pass (it would poison
    # the yaml with a fingerprint that never matches).
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    r = runner.RunResult('2int', 'gfortran', False, runner.PASS)
    runner.save_results([r])
    assert not yp.exists() or '2int' not in (yaml.safe_load(yp.read_text()) or {})
    # and a load must miss
    assert runner._load_cached('2int', 'gfortran', False) is None


def test_multi_file_artifact_set_any_cpp_changes_fp(tmp_path, monkeypatch):
    """Multi-file tests: the whole generated set is fingerprinted — a change
    in any of the .cpp files invalidates the cache."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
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
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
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


def test_codegen_check_fingerprint_conservative(tmp_path, monkeypatch):
    """codegen_check has no runnable artifacts: src/ mtime changes DO
    invalidate it (outcome decided by the transpiler itself)."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'passes').mkdir(parents=True)
    runner.CODEGEN_CHECK_DIR.mkdir(parents=True)
    (runner.CODEGEN_CHECK_DIR / 'gap_x.f').write_text('x')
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
    monkeypatch.setattr(runner, 'RESULTS_YAML', tmp_path / '0_fingerprints.yaml')
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_stale_fingerprint(tmp_path, monkeypatch):
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'new')
    yp.write_text(yaml.safe_dump({'x': {'i4_gfortran': 'old'}}))
    assert runner._load_cached('x', 'gfortran', False) is None


def test_load_cached_hit(tmp_path, monkeypatch):
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'same')
    yp.write_text(yaml.safe_dump({'x': {'i4_gfortran': 'same'}}))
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
    PASS; stale non-PASS entries are removed from the yaml."""
    monkeypatch = __import__('pytest').MonkeyPatch()
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    monkeypatch.setattr(runner, '_fingerprint',
                        lambda t, fc, i8: f'fp-{t}-{fc}-{i8}')
    ok = runner.RunResult('a', 'gfortran', False, runner.PASS)
    bad = runner.RunResult('b', 'gfortran', False, runner.DIFF)
    # pre-existing stale FAIL cache for b
    yp.write_text(yaml.safe_dump({'b': {'i4_gfortran': 'old'}}))
    runner.save_results([ok, bad])
    data = yaml.safe_load(yp.read_text()) or {}
    assert data.get('a', {}).get('i4_gfortran') == 'fp-a-gfortran-False'
    assert 'b' not in data  # FAIL not cached


def test_load_cached_rejects_non_pass_entries(tmp_path, monkeypatch):
    """A cached fingerprint for a test that has since failed is dropped by
    save_results; a stale yaml entry for a non-passing config never matches
    because _load_cached only ever reads it when a fresh PASS produced it."""
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'same')
    # A yaml entry exists but the fingerprint does not match current
    # artifacts (as if the source changed since the PASS was cached).
    yp.write_text(yaml.safe_dump({'x': {'i4_gfortran': 'different'}}))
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


def test_run_config_results_include_streamed_tests(tmp_path, monkeypatch):
    """run_config must return the FULL per-test result list.

    The ctest phase streams per-test outcomes live via on_result; those
    tests must ALSO land in the returned `results` list (summary table /
    save_results / todo_v2 sync consume the list, not the stream).  A
    regression here dropped every streamed PASS/DIFF from the summary.
    """
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    (runner.SINGLE_DIR).mkdir(parents=True)
    (runner.SINGLE_DIR / 't1.f').write_text('prog t1\nend')
    (runner.SINGLE_DIR / 't2.f').write_text('prog t2\nend')
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    gd = bd / 'gen' / 't1'
    gd.mkdir(parents=True)
    (gd / 't1.cpp').write_text('a')
    gd2 = bd / 'gen' / 't2'
    gd2.mkdir(parents=True)
    (gd2 / 't2.cpp').write_text('b')
    # built exes exist so the Fortran-cache phase does not re-run them
    for t in ('t1', 't2'):
        (bd / 'gen' / t / f'f2c_{t}_gfortran').write_text('exe')
        (bd / 'gen' / t / f'f2c_{t}_cpp').write_text('exe')

    streamed = []
    collected = []

    def fake_cmake(cmd, env, log_path, cwd=None, on_line=None, append=False):
        # Convert phase (ninja f2c_*_convert) → produce artifacts; ctest
        # phase → emit Passed lines the runner parses live.
        if 'ctest' in cmd:
            for ln in [" 1/2 Test #1: t1 ...... Passed 0.01 sec",
                       " 2/2 Test #2: t2 ......***Failed 0.01 sec"]:
                if on_line:
                    on_line(ln)
        else:
            _produce_artifacts(cmd, tmp_path)
        log_path.write_text('')
        return 0, []

    monkeypatch.setattr(runner, '_cmake', fake_cmake)
    monkeypatch.setattr(runner, '_ninja_targets',
                        lambda bd, env: {f'f2c_{t}_convert' for t in ('t1', 't2')})
    monkeypatch.setattr(runner, 'load_blacklist', lambda: {})
    monkeypatch.setattr(runner, 'discover_tests', lambda: ['t1', 't2'])
    monkeypatch.setattr(runner, '_load_cached', lambda t, fc, i8: None)
    monkeypatch.setattr(runner, '_prune_stale_fortran_cache', lambda *a, **k: None)
    # make phase_c require build+ctest, not codegen-check/cached
    monkeypatch.setattr(runner, 'classify_test', lambda t: 'e2e_single')
    monkeypatch.setattr(runner, 'is_codegen_check', lambda t: False)

    def on_result(r):
        streamed.append(r.test)

    results = runner.run_config('gfortran', False, ['t1', 't2'],
                                jobs=1, on_result=on_result)
    collected = [(r.test, r.status) for r in results]
    statuses = dict(collected)
    assert 't1' in statuses and statuses['t1'] == runner.PASS, collected
    assert 't2' in statuses and statuses['t2'] == runner.DIFF, collected
    assert len(collected) == 2, collected
    # streamed exactly once each (live + no assemble duplicate)
    assert sorted(streamed) == ['t1', 't2'], streamed


def test_run_config_target_progress_spans_all_phases(tmp_path, monkeypatch):
    """The progress bar's target total must cover convert + fortran build
    + cpp build + ctest diff targets (not just build/linked lines)."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    (runner.SINGLE_DIR).mkdir(parents=True)
    for t in ('t1', 't2', 't3'):
        (runner.SINGLE_DIR / f'{t}.f').write_text(f'prog {t}\nend')
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    for t in ('t1', 't2', 't3'):
        gd = bd / 'gen' / t
        gd.mkdir(parents=True)
        (gd / f'{t}.cpp').write_text('a')
        (bd / 'gen' / t / f'f2c_{t}_gfortran').write_text('exe')
        (bd / 'gen' / t / f'f2c_{t}_cpp').write_text('exe')

    class FakeProg:
        def __init__(self):
            self.stems = {}
            self.phases = []      # (name, total) recorded per phase()
            self.phase_done_n = 0
            self.verbose = True

        def phase(self, name, total):
            self.phases.append((name, total))

        def phase_done(self, n=1):
            self.phase_done_n += n

        def end_phase(self):
            pass

        def operating(self, stem, op):
            pass

        def update(self, result):
            self.stems[result.test] = result.status

    fp2 = FakeProg()

    def fake_cmake(cmd, env, log_path, cwd=None, on_line=None, append=False):
        if 'convert' in str(cmd):
            pass  # convert batch — runner counts whole phase after
        elif 'ctest' in cmd:
            for i, t in enumerate(('t1', 't2', 't3'), 1):
                if on_line:
                    on_line(f" {i}/3 Test #{i}: {t} ...... Passed 0.01 sec")
        else:
            _produce_artifacts(cmd, tmp_path)
        log_path.write_text('')
        return 0, []

    monkeypatch.setattr(runner, '_cmake', fake_cmake)
    monkeypatch.setattr(runner, '_ninja_targets',
                        lambda bd, env: {tg for t in ('t1', 't2', 't3')
                                         for tg in (f'f2c_{t}_convert',
                                                    f'f2c_{t}_gfortran',
                                                    f'f2c_{t}_cpp')})
    monkeypatch.setattr(runner, 'load_blacklist', lambda: {})
    monkeypatch.setattr(runner, 'discover_tests', lambda: ['t1', 't2', 't3'])
    monkeypatch.setattr(runner, '_load_cached', lambda t, fc, i8: None)
    monkeypatch.setattr(runner, '_prune_stale_fortran_cache', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'classify_test', lambda t: 'e2e_single')
    monkeypatch.setattr(runner, 'is_codegen_check', lambda t: False)

    results = runner.run_config('gfortran', False, ['t1', 't2', 't3'],
                                jobs=1, on_result=fp2.update)
    # three phases: convert(3) / build(6: 3 fortran + 3 cpp) / diff(3)
    assert fp2.phases == [('convert', 3), ('build', 6), ('diff', 3)], fp2.phases
    assert fp2.phase_done_n == 12, fp2.phase_done_n
    assert len(results) == 3


def test_partial_cache_hit_results_include_cached(tmp_path, monkeypatch):
    """Partial cache-hit: cached (PASS) tests must land in the returned
    results list alongside freshly built ones.

    Regression: cached entries were streamed via on_result but only the
    all-hit fast path appended them to `results`; a mix of cache-hit and
    to-build tests dropped the cached PASS results, so todo_v2 sync never
    saw them and a fully-green stem stayed open."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    (runner.SINGLE_DIR).mkdir(parents=True)
    for t in ('cached_t', 'fresh_t'):
        (runner.SINGLE_DIR / f'{t}.f').write_text(f'prog {t}\nend')
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    for t in ('cached_t', 'fresh_t'):
        gd = bd / 'gen' / t
        gd.mkdir(parents=True)
        (gd / f'{t}.cpp').write_text('a')
        (bd / 'gen' / t / f'f2c_{t}_gfortran').write_text('exe')
        (bd / 'gen' / t / f'f2c_{t}_cpp').write_text('exe')

    def fake_cmake(cmd, env, log_path, cwd=None, on_line=None, append=False):
        if 'ctest' in cmd:
            for i, t in enumerate(('fresh_t',), 1):
                if on_line:
                    on_line(f" 1/1 Test #1: {t} ...... Passed 0.01 sec")
        else:
            _produce_artifacts(cmd, tmp_path)
        log_path.write_text('')
        return 0, []

    monkeypatch.setattr(runner, '_cmake', fake_cmake)
    monkeypatch.setattr(runner, '_ninja_targets',
                        lambda bd, env: {tg for t in ('cached_t', 'fresh_t')
                                         for tg in (f'f2c_{t}_convert',
                                                    f'f2c_{t}_gfortran',
                                                    f'f2c_{t}_cpp')})
    monkeypatch.setattr(runner, 'load_blacklist', lambda: {})
    monkeypatch.setattr(runner, 'discover_tests', lambda: ['cached_t', 'fresh_t'])
    monkeypatch.setattr(runner, '_prune_stale_fortran_cache', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'classify_test', lambda t: 'e2e_single')
    monkeypatch.setattr(runner, 'is_codegen_check', lambda t: False)
    # cached_t hits the results cache; fresh_t does not.
    cached_r = runner.RunResult('cached_t', 'gfortran', False, runner.PASS)
    monkeypatch.setattr(runner, '_load_cached',
                        lambda t, fc, i8: cached_r if t == 'cached_t' else None)
    # fingerprint of cached_t must be computable (artifacts exist)
    monkeypatch.setattr(runner, '_fingerprint', lambda t, fc, i8: 'fp')

    results = runner.run_config('gfortran', False, ['cached_t', 'fresh_t'],
                                jobs=1)
    names = {r.test for r in results}
    assert 'cached_t' in names, f"cached PASS dropped: {results}"
    assert 'fresh_t' in names, f"fresh result missing: {results}"
    by = {r.test: r.status for r in results}
    assert by['cached_t'] == runner.PASS and by['fresh_t'] == runner.PASS, by


# ── stage statuses + chain-break ─────────────────────────────
def _produce_artifacts(cmd, tmp_path):
    """Leave the artifact every build target in *cmd* claims to produce.

    A build that SUCCEEDS leaves the artifact the runner's success check looks
    for, so a fake returning 0 must leave one too.  Without this the fake
    models a build that produced nothing — which is exactly the memory-pressure
    victim the runner now re-queues, so the fake would be exercising the
    opposite of what it means to test.
    """
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    for tgt in cmd:
        if not tgt.startswith('f2c_') or tgt.endswith('_convert'):
            continue
        name = tgt[len('f2c_'):]
        for suffix in ('_cpp', '_gfortran', '_ifort'):
            if name.endswith(suffix):
                name = name[: -len(suffix)]
                break
        d = bd / 'gen' / name
        d.mkdir(parents=True, exist_ok=True)
        (d / tgt).write_text('exe')


def _mk_run_env(tmp_path, monkeypatch, tests):
    """Scratch project env for run_config stage tests: one source + gen dir
    per test, standard ninja targets, no caches."""
    monkeypatch.setattr(runner, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner, 'TEST_DIR', tmp_path / 'tests')
    monkeypatch.setattr(runner, 'SINGLE_DIR', runner.TEST_DIR / 'e2e_single')
    monkeypatch.setattr(runner, 'CODEGEN_CHECK_DIR', runner.TEST_DIR / 'e2e_codegen_check')
    monkeypatch.setattr(runner, 'MULTI_DIR', runner.TEST_DIR / 'e2e_multi')
    monkeypatch.setattr(runner, 'UNIT_DIR', runner.TEST_DIR / 'unit')
    (tmp_path / 'src' / 'runtime').mkdir(parents=True)
    (tmp_path / 'src' / 'runtime' / 'common.h').write_text('h')
    runner.SINGLE_DIR.mkdir(parents=True)
    bd = tmp_path / 'build_test_v2_i4_gfortran'
    for t in tests:
        (runner.SINGLE_DIR / f'{t}.f').write_text(f'prog {t}\nend')
        (bd / 'gen' / t).mkdir(parents=True)
    monkeypatch.setattr(runner, '_ninja_targets',
                        lambda bd_, env: {tg for t in tests
                                          for tg in (f'f2c_{t}_convert',
                                                     f'f2c_{t}_gfortran',
                                                     f'f2c_{t}_cpp')})
    monkeypatch.setattr(runner, 'load_blacklist', lambda: {})
    monkeypatch.setattr(runner, 'discover_tests', lambda: tests)
    monkeypatch.setattr(runner, '_load_cached', lambda t, fc, i8: None)
    monkeypatch.setattr(runner, '_prune_stale_fortran_cache', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'classify_test', lambda t: 'e2e_single')
    monkeypatch.setattr(runner, 'is_codegen_check', lambda t: False)
    return bd


def _fake_cmake_recording(cmds, tmp_path=None, produce=True):
    """Record commands; optionally leave the artifacts a SUCCESSFUL build
    leaves.

    The artifact IS the build's success criterion, so a fake that returns 0
    without writing one is modelling a build that produced nothing — the
    memory-pressure victim the runner re-queues.  A test that wants a GIVEN
    artifact to be missing (a real build failure) writes whatever else it
    needs itself and leaves *produce* False.
    """
    def fake_cmake(cmd, env, log_path, cwd=None, on_line=None, append=False):
        cmds.append(list(cmd))
        if produce and tmp_path is not None:
            _produce_artifacts(cmd, tmp_path)
        log_path.write_text('')
        return 0, []
    return fake_cmake


def test_run_config_convert_fail_short_circuits(tmp_path, monkeypatch):
    """A convert failure reports CONVERT_FAIL and breaks the product chain:
    the C++ build and run/diff are skipped.  The Fortran reference is STILL
    built (a test-quality gate — the edd flow needs it to prove the Fortran
    is valid)."""
    _mk_run_env(tmp_path, monkeypatch, ['t1'])
    # no .cpp/.h pre-created → the convert target produces nothing
    cmds = []
    monkeypatch.setattr(runner, '_cmake', _fake_cmake_recording(cmds))
    results = runner.run_config('gfortran', False, ['t1'], jobs=1)
    assert [(r.test, r.status) for r in results] == \
        [('t1', runner.CONVERT_FAIL)], results
    flat = ' '.join(' '.join(c) for c in cmds)
    assert 'ctest' not in flat          # run/diff broken
    assert 'f2c_t1_cpp' not in flat     # C++ build broken
    assert 'f2c_t1_gfortran' in flat    # Fortran reference still built


def test_run_config_cpp_build_fail_short_circuits(tmp_path, monkeypatch):
    """A C++ build failure reports CPP_BUILD_FAIL and skips the run/diff."""
    bd = _mk_run_env(tmp_path, monkeypatch, ['t1'])
    (bd / 'gen' / 't1' / 't1.cpp').write_text('a')          # converted
    (bd / 'gen' / 't1' / 'f2c_t1_gfortran').write_text('exe')  # Fortran ok
    # f2c_t1_cpp NOT created → C++ build fails
    cmds = []
    monkeypatch.setattr(runner, '_cmake', _fake_cmake_recording(cmds))
    results = runner.run_config('gfortran', False, ['t1'], jobs=1)
    assert [(r.test, r.status) for r in results] == \
        [('t1', runner.CPP_BUILD_FAIL)], results
    flat = ' '.join(' '.join(c) for c in cmds)
    assert 'ctest' not in flat  # no run/diff without the C++ binary


def test_run_config_fortran_build_fail_short_circuits(tmp_path, monkeypatch):
    """A Fortran reference build failure reports FORTRAN_BUILD_FAIL and
    skips the run/diff."""
    bd = _mk_run_env(tmp_path, monkeypatch, ['t1'])
    (bd / 'gen' / 't1' / 't1.cpp').write_text('a')           # converted
    (bd / 'gen' / 't1' / 'f2c_t1_cpp').write_text('exe')     # C++ ok
    # f2c_t1_gfortran NOT created → Fortran reference build fails.  The fake
    # must not produce it either, or it would silently build the very artifact
    # this test says is missing.
    cmds = []
    monkeypatch.setattr(runner, '_cmake',
                        _fake_cmake_recording(cmds, tmp_path, produce=False))
    results = runner.run_config('gfortran', False, ['t1'], jobs=1)
    assert [(r.test, r.status) for r in results] == \
        [('t1', runner.FORTRAN_BUILD_FAIL)], results
    flat = ' '.join(' '.join(c) for c in cmds)
    assert 'ctest' not in flat  # no run/diff without the reference binary


# ── gen/ cleanup ─────────────────────────────────────────────
def test_drop_module_dirs(tmp_path):
    """gen/<test>/modules (configure-created, .mod-populated) is dropped —
    .mod files are compile-time only and recreated on the next build."""
    gd = tmp_path / 'gen'
    (gd / 'a' / 'modules').mkdir(parents=True)
    (gd / 'a' / 'modules' / 'm.mod').write_text('mod')
    (gd / 'a' / 'a.cpp').write_text('a')
    (gd / 'b' / 'modules').mkdir(parents=True)   # empty (configure-created)
    (gd / 'b' / 'b.h').write_text('b')
    (gd / 'c').mkdir(parents=True)               # no modules dir — untouched
    runner._drop_module_dirs(tmp_path)
    assert not (gd / 'a' / 'modules').exists()
    assert not (gd / 'b' / 'modules').exists()
    assert (gd / 'a' / 'a.cpp').exists() and (gd / 'b' / 'b.h').exists()
    assert (gd / 'c').is_dir()


def test_prune_gen_dirs_keeps_only_run_tests(tmp_path):
    """gen/ dirs for tests NOT in the current run (configure-created, not
    built) are dropped — a single-stem run leaves only that stem's dir."""
    gd = tmp_path / 'gen'
    (gd / 't1').mkdir(parents=True)
    (gd / 't1' / 't1.cpp').write_text('a')
    (gd / 't2').mkdir(parents=True)          # configured but not selected
    (gd / 't3' / 'modules').mkdir(parents=True)
    (gd / 'other').mkdir(parents=True)
    runner._prune_gen_dirs(tmp_path, {'t1', 't2'})
    assert (gd / 't1').is_dir() and (gd / 't2').is_dir()
    assert not (gd / 't3').exists()
    assert not (gd / 'other').exists()
