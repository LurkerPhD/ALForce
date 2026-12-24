"""Tests for staged-delete / wiped-index self-heal guardrail in TDD."""

from __future__ import annotations

import subprocess
from pathlib import Path

from edd import tdd as tdd_mod
from edd import todo_v2
from git_utils import git_head, git_restore_staged_deletes_present_on_disk


def _init_repo(tmp_path: Path) -> str:
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.email', 'test@example.com'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.name', 'Tester'], check=True)
    (tmp_path / 'src').mkdir()
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'src' / 'a.py').write_text('a = 0\n', encoding='utf-8')
    (tmp_path / 'src' / 'b.py').write_text('b = 0\n', encoding='utf-8')
    (tmp_path / 'tests' / 't1.f90').write_text('program t1\nend program t1\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'commit', '-qm', 'base'], check=True)
    return git_head(tmp_path)


def test_wiped_empty_index_restored_and_commits_only_declared_src(tmp_path: Path) -> None:
    head_before = _init_repo(tmp_path)
    (tmp_path / 'src' / 'a.py').write_text('a = 1\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'read-tree'], check=True)
    assert subprocess.run(
        ['git', '-C', str(tmp_path), 'ls-files'], capture_output=True, text=True, check=True,
    ).stdout == ''

    entry = todo_v2.Entry(id='gap_empty_idx', status='open', kind='e2e_single', fail_type='DIFF')
    errs = tdd_mod.git_guard_check(tmp_path, entry, head_before)
    assert errs == []
    assert (tmp_path / 'src' / 'a.py').read_text(encoding='utf-8') == 'a = 1\n'

    # Re-wipe before commit_src_with_output to verify independent self-heal there too.
    subprocess.run(['git', '-C', str(tmp_path), 'read-tree'], check=True)
    committed, err = tdd_mod.commit_src_with_output(
        tmp_path, entry, 'Tester/agent', files_changed=['src/a.py'],
    )
    assert committed is True, err
    assert err == ''
    assert (tmp_path / 'src' / 'a.py').read_text(encoding='utf-8') == 'a = 1\n'
    changed = subprocess.run(
        ['git', '-C', str(tmp_path), 'show', '--name-only', '--pretty=format:', 'HEAD'],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    assert changed == ['src/a.py']


def test_partially_wiped_index_restored_and_commits_only_declared_src(tmp_path: Path) -> None:
    head_before = _init_repo(tmp_path)
    (tmp_path / 'src' / 'a.py').write_text('a = 2\n', encoding='utf-8')
    subprocess.run(
        ['git', '-C', str(tmp_path), 'rm', '--cached', '-q', 'src/a.py', 'src/b.py'],
        check=True,
    )

    entry = todo_v2.Entry(id='gap_partial_idx', status='open', kind='e2e_single', fail_type='DIFF')
    assert tdd_mod.git_guard_check(tmp_path, entry, head_before) == []
    assert (tmp_path / 'src' / 'a.py').read_text(encoding='utf-8') == 'a = 2\n'

    subprocess.run(
        ['git', '-C', str(tmp_path), 'rm', '--cached', '-q', 'src/a.py', 'src/b.py'],
        check=True,
    )
    committed, err = tdd_mod.commit_src_with_output(
        tmp_path, entry, 'Tester/agent', files_changed=['src/a.py'],
    )
    assert committed is True, err
    assert err == ''
    changed = subprocess.run(
        ['git', '-C', str(tmp_path), 'show', '--name-only', '--pretty=format:', 'HEAD'],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    assert changed == ['src/a.py']


def test_normal_index_returns_empty(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    assert git_restore_staged_deletes_present_on_disk(tmp_path) == []


def test_repo_without_head_returns_empty(tmp_path: Path) -> None:
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / 'a.py').write_text('x = 1\n', encoding='utf-8')
    assert git_restore_staged_deletes_present_on_disk(tmp_path) == []


def test_real_staged_test_deletion_is_not_restored_and_is_rejected(tmp_path: Path) -> None:
    head_before = _init_repo(tmp_path)
    (tmp_path / 'src' / 'a.py').write_text('a = 3\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'rm', '-q', 'tests/t1.f90'], check=True)

    assert git_restore_staged_deletes_present_on_disk(tmp_path) == []
    assert not (tmp_path / 'tests' / 't1.f90').exists()

    entry = todo_v2.Entry(id='gap_rm_test', status='open', kind='e2e_single', fail_type='DIFF')
    errs = tdd_mod.git_guard_check(tmp_path, entry, head_before)
    assert any('tests/ was modified/deleted' in e and 'tests/t1.f90' in e for e in errs), errs
