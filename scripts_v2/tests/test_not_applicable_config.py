"""Unit tests for per-config ``alforce_declare_not_applicable`` support."""

from __future__ import annotations

import types
from pathlib import Path
from unittest.mock import patch

from scripts_v2.edd import runner, todo_v2, verify
from scripts_v2.flow import run as flow_run


def test_not_applicable_parses_width_and_compiler_axes(tmp_path: Path) -> None:
    bd = tmp_path / 'build'
    bd.mkdir()
    (bd / 'f2c_not_applicable.txt').write_text(
        'i8 case_i4_only\n'
        'ifort_i8 case_ifort_i8_only\n'
        'i4_gfortran case_gf_i4_only\n',
        encoding='utf-8',
    )

    assert flow_run._not_applicable(bd, 'gfortran', True) == {'case_i4_only'}
    assert flow_run._not_applicable(bd, 'ifort', True) == {'case_i4_only', 'case_ifort_i8_only'}
    assert flow_run._not_applicable(bd, 'gfortran', False) == {'case_gf_i4_only'}
    assert flow_run._not_applicable(bd, 'ifort', False) == set()


def test_run_config_returns_skip_when_zero_tests_registered(tmp_path: Path) -> None:
    bd = tmp_path / 'build_test_v2_i8_gfortran'
    bd.mkdir()
    tests_root = tmp_path / 'tests'
    tests_root.mkdir()
    with patch.object(flow_run, 'build_dir', return_value=bd), \
            patch.object(flow_run, '_foreign_source', return_value=None), \
            patch.object(flow_run, 'normalize_build_mode', return_value='release'), \
            patch.object(flow_run, '_cmake_fingerprint', return_value='fp1'), \
            patch.object(flow_run, '_registered', return_value=[]):
        (bd / 'build.ninja').write_text('', encoding='utf-8')
        (bd / '.cmake_args.fp').write_text('fp1', encoding='utf-8')
        (bd / '.cmake_registered.txt').write_text('', encoding='utf-8')
        (bd / 'f2c_not_applicable.txt').write_text('i8 gap_arpack_lanczos_mij\n', encoding='utf-8')
        seen: list[runner.RunResult] = []
        res = flow_run.run_config(
            'gfortran', True, ['gap_arpack_lanczos_mij'],
            mode='release', tests_root=tests_root, on_result=seen.append,
        )

    assert len(res) == 1
    assert res == seen
    assert res[0].test == 'gap_arpack_lanczos_mij'
    assert res[0].status == runner.SKIP
    assert res[0].detail == runner.NOT_APPLICABLE_DETAIL


def test_sync_with_results_accepts_not_applicable_skip_but_rejects_omission() -> None:
    known = {'case_i4_only': 'e2e_multi', 'case_omitted': 'e2e_single'}
    expected = {'i4_gfortran', 'i4_ifort', 'i8_gfortran', 'i8_ifort'}
    results = [
        runner.RunResult('case_i4_only', 'gfortran', False, runner.PASS),
        runner.RunResult('case_i4_only', 'ifort', False, runner.PASS),
        runner.RunResult('case_i4_only', 'gfortran', True, runner.SKIP,
                         detail=runner.NOT_APPLICABLE_DETAIL),
        runner.RunResult('case_i4_only', 'ifort', True, runner.SKIP,
                         detail=runner.NOT_APPLICABLE_DETAIL),
        runner.RunResult('case_omitted', 'gfortran', False, runner.PASS),
        runner.RunResult('case_omitted', 'ifort', False, runner.PASS),
    ]
    synced = todo_v2.sync_with_results(
        [], results, known, set(), expected_configs=expected, blacklist_by_group={},
    )
    by_id = {e.id: e for e in synced}
    assert by_id['case_i4_only'].status == 'done'
    assert by_id['case_i4_only'].configs == []
    assert by_id['case_omitted'].status == 'open'
    assert by_id['case_omitted'].configs == ['i8_gfortran', 'i8_ifort']


def test_verify_regression_accepts_partial_not_applicable_and_rejects_all_skipped() -> None:
    entry = types.SimpleNamespace(id='case_i4_only', test='case_i4_only', configs=[])
    partial_ok = [
        runner.RunResult('case_i4_only', 'gfortran', False, runner.PASS),
        runner.RunResult('case_i4_only', 'ifort', False, runner.PASS),
        runner.RunResult('case_i4_only', 'gfortran', True, runner.SKIP,
                         detail=runner.NOT_APPLICABLE_DETAIL),
        runner.RunResult('case_i4_only', 'ifort', True, runner.SKIP,
                         detail=runner.NOT_APPLICABLE_DETAIL),
    ]
    all_skipped = [
        runner.RunResult('case_i4_only', fc, i8, runner.SKIP,
                         detail=runner.NOT_APPLICABLE_DETAIL)
        for fc in ('gfortran', 'ifort') for i8 in (False, True)
    ]
    empty_bl = {'common': set(), 'gfortran': set(), 'ifort': set(), 'i4': set(), 'i8': set()}
    with patch.object(verify.runner, 'load_blacklist', return_value=empty_bl):
        with patch.object(verify, '_run_all', return_value=partial_ok):
            assert verify.verify_regression(entry) is True
        with patch.object(verify, '_run_all', return_value=all_skipped):
            assert verify.verify_regression(entry) is False
