"""Unit tests for the four-kind test classification (runner.classify_test).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


def test_unit_kind():
    # tests/unit/test_*.py files
    unit_tests = [t for t in runner.discover_tests()
                  if runner.classify_test(t) == runner.KIND_UNIT]
    assert any('test_abi' in t for t in unit_tests), unit_tests[:10]


def test_e2e_single_kind():
    assert runner.classify_test('2int') == runner.KIND_E2E_SINGLE
    assert runner.classify_test('acos') == runner.KIND_E2E_SINGLE


def test_e2e_multi_kind():
    # any multi-file test dir with CMakeLists.txt (and no CODEGEN_CHECK marker)
    multi = [t for t in runner.discover_tests()
             if runner.classify_test(t) == runner.KIND_E2E_MULTI]
    assert multi, 'no e2e_multi tests discovered'
    for t in multi:
        assert (runner.MULTI_DIR / t / 'CMakeLists.txt').is_file()


def test_codegen_check_kind():
    # gap_a82int is a multi-file test with CODEGEN_CHECK markers — must be
    # classified codegen_check (v1 semantics: marker wins over dir).
    conv = [t for t in runner.discover_tests()
            if runner.classify_test(t) == runner.KIND_CODEGEN_CHECK]
    assert conv, 'no codegen_check tests discovered'
    assert 'gap_a82int' in conv


def test_discover_includes_unit():
    tests = runner.discover_tests()
    unit = [t for t in tests if t.startswith('test_')]
    assert unit, 'discover_tests must include unit tests'
    assert 'conftest' not in tests  # conftest.py is not a test


def test_all_kinds_covered():
    tests = runner.discover_tests()
    kinds = {runner.classify_test(t) for t in tests}
    assert kinds == set(runner.ALL_KINDS), kinds


def test_kind_filter_selection():
    all_t = runner.discover_tests()
    unit_only = [t for t in all_t
                 if runner.classify_test(t) == runner.KIND_UNIT]
    assert unit_only and all(
        runner.classify_test(t) == runner.KIND_UNIT for t in unit_only)
