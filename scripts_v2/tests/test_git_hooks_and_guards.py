"""Tests for git hook guards (.githooks/commit-msg, pre-merge-commit) and AGENTS link check."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMIT_MSG_HOOK = ROOT / '.githooks' / 'commit-msg'
PRE_MERGE_HOOK = ROOT / '.githooks' / 'pre-merge-commit'

sys.path.insert(0, str(ROOT / 'scripts_v2'))
from util import check_harness_invariants as gate  # noqa: E402


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    clean_env = {
        k: v for k, v in os.environ.items()
        if not k.startswith('GIT_')
    }
    if env:
        clean_env.update(env)
    return subprocess.run(
        ['git', *args],
        cwd=repo,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-b', 'master')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Test')
    (repo / 'README.md').write_text('hello\n', encoding='utf-8')
    _git(repo, 'add', 'README.md')
    _git(repo, 'commit', '-m', 'chore: init')
    return repo


def _run_commit_msg(repo: Path, msg: str) -> subprocess.CompletedProcess:
    msg_file = repo / '.git' / 'TEST_COMMIT_EDITMSG'
    msg_file.write_text(msg, encoding='utf-8')
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    return subprocess.run(
        ['bash', str(COMMIT_MSG_HOOK), str(msg_file)],
        cwd=repo,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_commit_msg_rejects_cjk(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    res = _run_commit_msg(repo, 'fix: 修复问题\n')
    assert res.returncode == 1
    assert 'English' in res.stderr


def test_commit_msg_rejects_missing_prefix(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    res = _run_commit_msg(repo, 'updated something without prefix\n')
    assert res.returncode == 1
    assert 'conventional prefix' in res.stderr


def test_commit_msg_rejects_gap_staging_src(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    (repo / 'src').mkdir()
    (repo / 'src' / 'a.py').write_text('x = 1\n', encoding='utf-8')
    _git(repo, 'add', 'src/a.py')
    res = _run_commit_msg(repo, 'gap: repro mixing src\n')
    assert res.returncode == 1
    assert 'must only touch tests/' in res.stderr


def test_commit_msg_accepts_valid_english_messages(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    for msg in (
        'fix: resolve allocatable return leak\n\nDetailed English body.\n',
        'gap: add minimal allocatable repro\n',
        'refactor(harness): tighten static gates\n',
        'Revert "fix: something"\n',
    ):
        res = _run_commit_msg(repo, msg)
        assert res.returncode == 0, f'{msg!r} rejected: {res.stderr}'


def test_pre_merge_commit_rejects_single_commit_noff_on_master(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, 'checkout', '-b', 'feat-one')
    (repo / 'one.txt').write_text('1\n', encoding='utf-8')
    _git(repo, 'add', 'one.txt')
    _git(repo, 'commit', '-m', 'feat: single commit')
    _git(repo, 'checkout', 'master')
    _git(repo, 'merge', '--no-ff', '--no-commit', 'feat-one')

    clean_env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    res = subprocess.run(
        ['bash', str(PRE_MERGE_HOOK)],
        cwd=repo,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert 'single-commit branch' in res.stderr


def test_pre_merge_commit_allows_two_commit_noff_on_master(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path)
    _git(repo, 'checkout', '-b', 'feat-two')
    for idx in (1, 2):
        (repo / f'f{idx}.txt').write_text(f'{idx}\n', encoding='utf-8')
        _git(repo, 'add', f'f{idx}.txt')
        _git(repo, 'commit', '-m', f'feat: commit {idx}')
    _git(repo, 'checkout', 'master')
    _git(repo, 'merge', '--no-ff', '--no-commit', 'feat-two')

    clean_env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    res = subprocess.run(
        ['bash', str(PRE_MERGE_HOOK)],
        cwd=repo,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr


def test_harness_invariants_checks_agents_markdown_links(tmp_path: Path) -> None:
    fake_repo = tmp_path / 'fake'
    fake_repo.mkdir()
    (fake_repo / 'AGENTS.md').write_text('See [missing](no_such_file.md).\n', encoding='utf-8')
    errors = gate.check_resources(fake_repo)
    assert any('broken-skill-link' in e and 'no_such_file.md' in e for e in errors)


def test_scratch_debris_flags_probe_dirs_and_nested_elfs(tmp_path: Path, monkeypatch) -> None:
    from util import check_no_scratch_debris as debris

    monkeypatch.setattr(debris, 'ROOT', tmp_path)
    (tmp_path / '_scratch_alloc').mkdir()
    (tmp_path / '_scratch_alloc' / 'repro.f90').write_text('end\n', encoding='utf-8')
    (tmp_path / '.probe_tmp').mkdir()
    (tmp_path / '.probe_tmp' / 'a.txt').write_text('hi\n', encoding='utf-8')
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'bin_out').write_bytes(b'\x7fELF\x02\x01\x01\x00')

    hits = dict(debris.find_debris([
        '_scratch_alloc/repro.f90',
        '.probe_tmp/a.txt',
        'sub/bin_out',
    ]))
    assert '_scratch_alloc/repro.f90' in hits and 'scratch/probe' in hits['_scratch_alloc/repro.f90']
    assert '.probe_tmp/a.txt' in hits and 'scratch/probe' in hits['.probe_tmp/a.txt']
    assert 'sub/bin_out' in hits and 'ELF' in hits['sub/bin_out']
