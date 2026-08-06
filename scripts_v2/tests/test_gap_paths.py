"""Tests for gap test path classification (edd/gap.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import gap  # noqa: E402


# ── is_gap_test_path ──────────────────────────────────────────
def test_is_gap_single_file():
    assert gap.is_gap_test_path('tests/e2e_single/gap_abc.f', 'gap_abc')
    assert not gap.is_gap_test_path('tests/e2e_single/gap_abc.f', 'gap_xyz')
    assert not gap.is_gap_test_path('tests/e2e_single/other.f', 'gap_abc')


def test_is_gap_multi_dir_file():
    assert gap.is_gap_test_path('tests/e2e_multi/gap_abc/main.f', 'gap_abc')
    assert gap.is_gap_test_path('tests/e2e_multi/gap_abc/CMakeLists.txt',
                                'gap_abc')


def test_is_gap_unit_py():
    assert gap.is_gap_test_path('tests/unit/test_gap_abc.py', 'gap_abc')
    assert gap.is_gap_test_path('tests/unit/test_other.py', 'gap_abc') is False


def test_is_gap_bare_dir(tmp_path, monkeypatch):
    from edd.config import PROJECT_ROOT as real_root
    monkeypatch.setattr(gap, 'PROJECT_ROOT', tmp_path)
    d = tmp_path / 'tests' / 'e2e_multi' / 'gap_abc'
    d.mkdir(parents=True)
    assert gap.is_gap_test_path('tests/e2e_multi/gap_abc', 'gap_abc')
    assert not gap.is_gap_test_path('tests/e2e_multi/gap_xyz', 'gap_abc')


# ── classify_gap_test_path ────────────────────────────────────
def test_classify_unit():
    assert gap.classify_gap_test_path('tests/unit/test_gap_abc.py',
                                      'gap_abc')[0] == 'unit'


def test_classify_convert_only():
    fmt, tname, cpath = gap.classify_gap_test_path(
        'tests/e2e_convert_only/gap_abc.f', 'gap_abc')
    assert (fmt, tname) == ('convert_only', 'gap_abc')
    assert cpath == 'tests/e2e_convert_only/gap_abc.f'


def test_classify_e2e_single():
    fmt, tname, _ = gap.classify_gap_test_path('tests/e2e_single/gap_abc.f',
                                               'gap_abc')
    assert (fmt, tname) == ('e2e_single', 'gap_abc')


def test_classify_e2e_multi_file():
    fmt, tname, cpath = gap.classify_gap_test_path(
        'tests/e2e_multi/gap_abc/main.f', 'gap_abc')
    assert (fmt, tname) == ('e2e_multi', 'gap_abc')
    assert cpath == 'tests/e2e_multi/gap_abc/'


def test_classify_e2e_multi_bare_dir():
    fmt, tname, _ = gap.classify_gap_test_path('tests/e2e_multi/gap_abc',
                                               'gap_abc')
    assert (fmt, tname) == ('e2e_multi', 'gap_abc')


def test_classify_wrong_prefix_rejected():
    assert gap.classify_gap_test_path('tests/e2e_single/gap_xyz.f',
                                      'gap_abc')[0] is None


def test_classify_non_test_path():
    assert gap.classify_gap_test_path('src/passes/a.py', 'gap_abc')[0] is None


def test_cleanup_invalid_tests(tmp_path, monkeypatch):
    from edd.config import PROJECT_ROOT as real_root
    monkeypatch.setattr(gap, 'PROJECT_ROOT', tmp_path)
    (tmp_path / 'tests').mkdir()
    bad = tmp_path / 'tests' / 'gap_bad.f'
    bad.write_text('x')
    gap.cleanup_invalid_tests({'tests/gap_bad.f'})
    assert not bad.exists()
