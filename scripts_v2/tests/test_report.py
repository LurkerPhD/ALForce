"""Unit tests for the report contract (agent output schema validation).

Run:  python3 -m pytest scripts_v2/tests/ -q
"""
import json
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import report  # noqa: E402


def _good():
    return {'schema_version': 1, 'id': 'gap_aaa', 'conclusion': 'fixed',
            'root_cause': 'x', 'files_changed': ['src/passes/a.py'],
            'verification': [{'command': 'pytest t', 'result': 'pass'}]}


def test_valid_report():
    assert report.validate_report(_good(), 'gap_aaa') == []


def test_wrong_id():
    errs = report.validate_report({**_good(), 'id': 'other'}, 'gap_aaa')
    assert any('does not match' in e for e in errs)


def test_prefixed_id_accepted():
    # agent may stamp the report id with a timestamp prefix
    # (tdd_<ts>_<entry_id>_report.json); ownership is by suffix match.
    errs = report.validate_report(
        {**_good(), 'id': 'tdd_20260807_110828_gap_aaa'}, 'gap_aaa')
    assert errs == []


def test_files_out_of_scope():
    errs = report.validate_report({**_good(), 'files_changed': ['tests/x.f']},
                                  'gap_aaa')
    assert any('out of scope' in e for e in errs)
    errs = report.validate_report({**_good(), 'files_changed': ['src/']}, 'gap_aaa')
    assert errs == []  # src/ prefix is the boundary; a dir entry passes


def test_bad_conclusion():
    errs = report.validate_report({**_good(), 'conclusion': 'maybe'}, 'gap_aaa')
    assert any('conclusion' in e for e in errs)


def test_empty_files_changed():
    errs = report.validate_report({**_good(), 'files_changed': []}, 'gap_aaa')
    assert any('non-empty' in e for e in errs)


def test_need_help_relaxes_files_scope():
    """need_help declares the committed test case broken — outside the
    reach of any src/ fix — so files_changed is descriptive, not a src/
    change list.  Rejecting a tests/ path here blind-retries a case that
    can never be fixed by src/ (observed: the test_lexer need_help report
    looped forever on its tests/ path)."""
    need = {**_good(), 'conclusion': 'need_help'}
    # tests/ path describing the broken infra: must NOT be an error
    errs = report.validate_report({**need, 'files_changed': ['tests/x.f']},
                                  'gap_aaa')
    assert errs == []
    # empty files_changed: must NOT be an error either
    errs = report.validate_report({**need, 'files_changed': []}, 'gap_aaa')
    assert errs == []
    # a fixed report with a tests/ path stays a hard error
    errs = report.validate_report({**_good(), 'files_changed': ['tests/x.f']},
                                  'gap_aaa')
    assert any('out of scope' in e for e in errs)


def test_verification_contract():
    errs = report.validate_report({**_good(), 'verification': []}, 'gap_aaa')
    assert any('verification' in e for e in errs)
    errs = report.validate_report(
        {**_good(), 'verification': [{'command': 'x', 'result': 'maybe'}]},
        'gap_aaa')
    assert any('result must be' in e for e in errs)


def test_schema_version():
    errs = report.validate_report({**_good(), 'schema_version': 2}, 'gap_aaa')
    assert any('schema_version' in e for e in errs)


def test_load_missing_file(tmp_path):
    rep, errs = report.validate_report_file(tmp_path / 'nope.json', 'gap_aaa')
    assert rep is None and any('missing' in e for e in errs)


def test_load_invalid_json(tmp_path):
    p = tmp_path / 'r.json'
    p.write_text('{not json', encoding='utf-8')
    rep, errs = report.validate_report_file(p, 'gap_aaa')
    assert rep is None and any('valid JSON' in e for e in errs)


def _touch(path, ts):
    import os
    os.utime(path, (ts, ts))


def test_report_path_prefers_exact(tmp_path):
    root = tmp_path
    exact = root / 'tdd_log' / 'gap_aaa_report.json'
    exact.parent.mkdir()
    exact.write_text('{}')
    prefixed = root / 'tdd_log' / 'tdd_100000_gap_aaa_report.json'
    prefixed.write_text('{}')
    _touch(prefixed, 1000.0)
    assert report.report_path(root, 'gap_aaa') == exact


def test_report_path_falls_back_to_newest_prefixed(tmp_path):
    # no filename protocol: with no exact file, the newest prefixed
    # report (retried agent attempt) is located.
    root = tmp_path
    d = root / 'tdd_log'
    d.mkdir()
    old = d / 'tdd_090000_gap_aaa_report.json'
    old.write_text('{}')
    _touch(old, 1000.0)
    new = d / 'tdd_110000_gap_aaa_report.json'
    new.write_text('{}')
    _touch(new, 2000.0)
    assert report.report_path(root, 'gap_aaa') == new


def test_report_path_missing_returns_exact(tmp_path):
    root = tmp_path
    assert report.report_path(root, 'gap_aaa') == root / 'tdd_log' / 'gap_aaa_report.json'


def test_report_path_does_not_alias_stripped_test_prefix(tmp_path):
    """Exact entry isolation: ``test_gap_aaa`` never aliases ``gap_aaa_report.json``."""
    rdir = tmp_path / 'tdd_log'
    rdir.mkdir()
    p = rdir / 'gap_aaa_report.json'
    p.write_text(json.dumps(_good()), encoding='utf-8')
    assert report.report_path(tmp_path, 'test_gap_aaa') == rdir / 'test_gap_aaa_report.json'


def test_validate_id_rejects_stripped_test_prefix():
    """The report id ``gap_aaa`` must NOT match sibling entry ``test_gap_aaa``."""
    errs = report.validate_report({**_good(), 'id': 'gap_aaa'}, 'test_gap_aaa')
    assert any('does not match' in e for e in errs)


def test_validate_id_still_rejects_unrelated_strip():
    """Only the exact test_-stripped id is accepted — never a different id."""
    errs = report.validate_report({**_good(), 'id': 'other_aaa'}, 'test_gap_aaa')
    assert any('does not match' in e for e in errs)


# ── no variant allowance: tests/ paths are out of scope ─────────────

def test_fixed_rejects_untracked_gap_variant(tmp_path):
    """The normal TDD fixer only repairs src/.  A new (untracked) gap
    test declared in files_changed is NOT a commit target any more: the
    flow has no commit_gap_variant step, so accepting the path would
    promise a commit the flow never makes.  The contract is src/-only
    even when the path is named like a variant and does not exist in
    git yet (that allowance was removed with the automatic variant
    collection)."""
    git_repo = tmp_path / 'repo'
    git_repo.mkdir()
    import subprocess
    subprocess.run(['git', 'init', '-q'], cwd=git_repo, check=True)
    variant = git_repo / 'tests/e2e_single/gap_aaa_variant.f'
    variant.parent.mkdir(parents=True)
    variant.write_text('* gap variant\n', encoding='utf-8')
    rep = {**_good(), 'files_changed': ['src/passes/a.py',
                                        'tests/e2e_single/gap_aaa_variant.f']}
    errs = report.validate_report(rep, 'gap_aaa', root=git_repo)
    assert any('out of scope' in e for e in errs)


def test_fixed_rejects_tracked_variant_path(tmp_path):
    """MODIFYING a tracked test stays out of scope — that is the
    git-guard's domain (test weakening), never allowed here."""
    import subprocess
    git_repo = tmp_path / 'repo'
    git_repo.mkdir()
    subprocess.run(['git', 'init', '-q'], cwd=git_repo, check=True)
    variant = git_repo / 'tests/e2e_single/gap_aaa_variant.f'
    variant.parent.mkdir(parents=True)
    variant.write_text('* gap variant\n', encoding='utf-8')
    subprocess.run(['git', 'add', '.'], cwd=git_repo, check=True)
    subprocess.run(['git', '-c', 'user.email=t@t', '-c', 'user.name=t',
                    'commit', '-qm', 'x'], cwd=git_repo, check=True)
    rep = {**_good(), 'files_changed': ['src/passes/a.py',
                                        'tests/e2e_single/gap_aaa_variant.f']}
    errs = report.validate_report(rep, 'gap_aaa', root=git_repo)
    assert any('out of scope' in e for e in errs)


def test_fixed_rejects_non_variant_tests_path(tmp_path):
    """A tests/ path that is not gap-variant naming (e.g. a random new
    test file) stays out of scope even when untracked."""
    import subprocess
    git_repo = tmp_path / 'repo'
    git_repo.mkdir()
    subprocess.run(['git', 'init', '-q'], cwd=git_repo, check=True)
    other = git_repo / 'tests/e2e_single/other.f'
    other.parent.mkdir(parents=True)
    other.write_text('* other\n', encoding='utf-8')
    rep = {**_good(), 'files_changed': ['src/passes/a.py',
                                        'tests/e2e_single/other.f']}
    errs = report.validate_report(rep, 'gap_aaa', root=git_repo)
    assert any('out of scope' in e for e in errs)


def test_variant_path_rejected_with_or_without_root(tmp_path):
    """The src/-only contract holds whether or not the caller passes
    ``root``; the untracked-variant allowance is gone for every caller."""
    git_repo = tmp_path / 'repo'
    git_repo.mkdir()
    import subprocess
    subprocess.run(['git', 'init', '-q'], cwd=git_repo, check=True)
    variant = git_repo / 'tests/e2e_single/gap_aaa_variant.f'
    variant.parent.mkdir(parents=True)
    variant.write_text('* variant\n', encoding='utf-8')
    rep = {**_good(), 'files_changed': ['src/passes/a.py',
                                        'tests/e2e_single/gap_aaa_variant.f']}
    assert any('out of scope' in e
               for e in report.validate_report(rep, 'gap_aaa', root=git_repo))
    assert any('out of scope' in e
               for e in report.validate_report(rep, 'gap_aaa'))


def test_fixed_requires_src_entry():
    """Variant tests alone cannot make a report fixed — conclusion=fixed
    means a src/ change was made."""
    rep = {**_good(), 'files_changed': ['tests/e2e_single/gap_aaa_variant.f']}
    errs = report.validate_report(rep, 'gap_aaa')
    assert any('at least one src/' in e for e in errs)


def test_not_fixed_allows_empty_files_changed_but_keeps_src_scope():
    """not_fixed may leave src/ untouched (files_changed=[]), while any
    declared files_changed entries must still stay under src/."""
    nf = {**_good(), 'conclusion': 'not_fixed', 'files_changed': []}
    assert report.validate_report(nf, 'gap_aaa') == []
    # non-list files_changed stays invalid
    errs_bad_type = report.validate_report({**nf, 'files_changed': None}, 'gap_aaa')
    assert any('non-empty' in e for e in errs_bad_type)
    # tests/ path in not_fixed stays out of scope
    errs_scope = report.validate_report({**nf, 'files_changed': ['tests/x.f']}, 'gap_aaa')
    assert any('out of scope' in e for e in errs_scope)
