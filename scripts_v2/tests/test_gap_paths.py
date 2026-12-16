"""Tests for gap test path classification (edd/gap.py)."""
import json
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


def test_is_gap_companion_inc_and_header():
    assert gap.is_gap_test_path('tests/e2e_single/gap_abc.inc', 'gap_')
    assert gap.is_gap_test_path('tests/codegen_check/gap_abc.h', 'gap_')
    assert not gap.is_gap_test_path('tests/e2e_single/other.inc', 'gap_')
    assert not gap.is_gap_test_path('tests/unit/gap_abc.inc', 'gap_')


def test_is_gap_bare_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(gap, 'PROJECT_ROOT', tmp_path)
    d = tmp_path / 'tests' / 'e2e_multi' / 'gap_abc'
    d.mkdir(parents=True)
    assert gap.is_gap_test_path('tests/e2e_multi/gap_abc', 'gap_abc')
    assert not gap.is_gap_test_path('tests/e2e_multi/gap_xyz', 'gap_abc')


# ── classify_gap_test_path ────────────────────────────────────
def test_classify_unit():
    assert gap.classify_gap_test_path('tests/unit/test_gap_abc.py',
                                      'gap_abc')[0] == 'unit'


def test_classify_codegen_check():
    fmt, tname, cpath = gap.classify_gap_test_path(
        'tests/codegen_check/gap_abc.f', 'gap_abc')
    assert (fmt, tname) == ('codegen_check', 'gap_abc')
    assert cpath == 'tests/codegen_check/gap_abc.f'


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
    monkeypatch.setattr(gap, 'PROJECT_ROOT', tmp_path)
    (tmp_path / 'tests').mkdir()
    bad = tmp_path / 'tests' / 'gap_bad.f'
    bad.write_text('x')
    gap.cleanup_invalid_tests({'tests/gap_bad.f'})
    assert not bad.exists()


# ── archive_et_reports ────────────────────────────────────────
def _report(conclusion, files, entry_id='gap_abc'):
    return {'schema_version': 1, 'id': entry_id, 'conclusion': conclusion,
            'root_cause': 'r', 'files_changed': files, 'verification': []}


def test_archive_extract_report_exact_name(tmp_path):
    """Extract-gap report at the exact tdd-lookup name must be archived."""
    tdd = tmp_path / 'tdd_log'
    tdd.mkdir()
    (tdd / 'gap_abc_report.json').write_text(
        json.dumps(_report('created', ['tests/e2e_single/gap_abc.f'])))
    archived = gap.archive_et_reports(tmp_path, 'gap_abc')
    assert not (tdd / 'gap_abc_report.json').exists()
    assert (tdd / 'et_archive' / 'gap_abc_report.json').exists()
    assert archived == ['tdd_log/et_archive/gap_abc_report.json']


def test_archive_extract_report_prefixed_variant(tmp_path):
    """Timestamp-prefixed extract reports are archived too."""
    tdd = tmp_path / 'tdd_log'
    tdd.mkdir()
    (tdd / 'tdd_100_gap_abc_report.json').write_text(
        json.dumps(_report('not_created', ['tests/unit/test_gap_abc.py'])))
    gap.archive_et_reports(tmp_path, 'gap_abc')
    assert not (tdd / 'tdd_100_gap_abc_report.json').exists()
    assert (tdd / 'et_archive' / 'tdd_100_gap_abc_report.json').exists()


def test_archive_leaves_tdd_report_untouched(tmp_path):
    """A valid tdd-phase report (fixed) at the same name is left alone."""
    tdd = tmp_path / 'tdd_log'
    tdd.mkdir()
    fixed = tdd / 'gap_abc_report.json'
    fixed.write_text(json.dumps(_report('fixed', ['src/lowering/a.py'])))
    assert gap.archive_et_reports(tmp_path, 'gap_abc') == []
    assert fixed.exists()
    assert not (tdd / 'et_archive').exists()


def test_archive_ignores_other_entries(tmp_path):
    """Reports of other entries are never touched."""
    tdd = tmp_path / 'tdd_log'
    tdd.mkdir()
    other = tdd / 'gap_other_report.json'
    other.write_text(json.dumps(_report('created', ['tests/e2e_single/gap_other.f'],
                                        entry_id='gap_other')))
    assert gap.archive_et_reports(tmp_path, 'gap_abc') == []
    assert other.exists()


def test_archive_missing_tdd_log(tmp_path):
    assert gap.archive_et_reports(tmp_path, 'gap_abc') == []


def test_collect_gap_commit_paths_includes_companion_headers():
    et_tests = {'e2e_single': {'gap_foo': 'tests/e2e_single/gap_foo.F'}}
    untracked = [
        'tests/e2e_single/gap_foo.F',
        'tests/e2e_single/gap_foo.inc',
        'tests/e2e_single/gap_foo_extra.h',
        'tests/e2e_single/unrelated.inc',
        'tests/codegen_check/gap_other.inc',
    ]
    assert gap.collect_gap_commit_paths(et_tests, untracked, 'gap_') == [
        'tests/e2e_single/gap_foo.F',
        'tests/e2e_single/gap_foo.inc',
        'tests/e2e_single/gap_foo_extra.h',
    ]


def test_find_unaccounted_test_paths():
    et_tests = {
        'e2e_single': {'gap_foo': 'tests/e2e_single/gap_foo.F'},
        'e2e_multi': {'gap_bar': 'tests/e2e_multi/gap_bar/'},
    }
    untracked = [
        'tests/e2e_single/gap_foo.F',
        'tests/e2e_single/gap_foo.inc',
        'tests/e2e_single/helper.inc',
        'tests/e2e_multi/gap_bar/defs.inc',
        'tests/e2e_multi/gap_bar/CMakeLists.txt',
    ]
    assert gap.find_unaccounted_test_paths(et_tests, untracked, 'gap_') == [
        'tests/e2e_single/helper.inc',
    ]
