"""Tests for .githooks/pre-push submodule auto-push to matching remote."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_PATH = REPO_ROOT / '.githooks' / 'pre-push'


def _git(cwd: Path, *args: str, env: dict[str, str] | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    base_env = os.environ.copy()
    base_env.update({
        'GIT_AUTHOR_NAME': 'Test User',
        'GIT_AUTHOR_EMAIL': 'test@example.com',
        'GIT_COMMITTER_NAME': 'Test User',
        'GIT_COMMITTER_EMAIL': 'test@example.com',
        'GIT_CONFIG_NOSYSTEM': '1',
        'HOME': str(cwd),
    })
    if env:
        base_env.update(env)
    return subprocess.run(
        ['git', '-C', str(cwd), *args],
        capture_output=True,
        text=True,
        env=base_env,
        check=check,
    )


def _setup_repos(tmp_path: Path) -> dict[str, Path]:
    sub_origin = tmp_path / 'sub_origin.git'
    sub_github = tmp_path / 'sub_github.git'
    sup_origin = tmp_path / 'sup_origin.git'
    sup_github = tmp_path / 'sup_github.git'
    for bare in (sub_origin, sub_github, sup_origin, sup_github):
        bare.mkdir()
        _git(bare, 'init', '--bare', '-b', 'master')

    sub_seed = tmp_path / 'sub_seed'
    sub_seed.mkdir()
    _git(sub_seed, 'init', '-b', 'master')
    (sub_seed / 'a.txt').write_text('v1\n', encoding='utf-8')
    _git(sub_seed, 'add', 'a.txt')
    _git(sub_seed, 'commit', '-m', 'sub v1')
    _git(sub_seed, 'remote', 'add', 'origin', str(sub_origin))
    _git(sub_seed, 'remote', 'add', 'github', str(sub_github))
    _git(sub_seed, 'push', 'origin', 'master')
    _git(sub_seed, 'push', 'github', 'master')

    sup = tmp_path / 'sup'
    sup.mkdir()
    _git(sup, 'init', '-b', 'master')
    _git(sup, 'remote', 'add', 'origin', str(sup_origin))
    _git(sup, 'remote', 'add', 'github', str(sup_github))
    hooks_dir = sup / 'hooks'
    hooks_dir.mkdir()
    hook_copy = hooks_dir / 'pre-push'
    hook_copy.write_bytes(HOOK_PATH.read_bytes())
    hook_copy.chmod(0o755)
    _git(sup, 'config', 'core.hooksPath', str(hooks_dir))
    _git(sup, 'config', 'protocol.file.allow', 'always')
    _git(sup, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-b', 'master', str(sub_github), 'ALCorpora')
    _git(sup, 'config', 'submodule.recurse', 'false')
    _git(sup, '-C', 'ALCorpora', 'remote', 'set-url', 'origin', str(sub_origin))
    _git(sup, '-C', 'ALCorpora', 'remote', 'add', 'github', str(sub_github))
    _git(sup, 'commit', '-m', 'init superproject with ALCorpora')
    _git(sup, 'push', 'origin', 'master')
    _git(sup, 'push', 'github', 'master')

    return {
        'sup': sup,
        'sub': sup / 'ALCorpora',
        'sub_seed': sub_seed,
        'sub_origin': sub_origin,
        'sub_github': sub_github,
        'sup_origin': sup_origin,
        'sup_github': sup_github,
    }


def _rev(repo: Path, ref: str = 'HEAD') -> str:
    return _git(repo, 'rev-parse', ref).stdout.strip()


def test_dry_run_and_default_push_do_not_mutate_submodule_remote(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    sub_gh_before = _rev(r['sub_github'], 'refs/heads/master')
    sub_orig_before = _rev(r['sub_origin'], 'refs/heads/master')
    sup_gh_before = _rev(r['sup_github'], 'refs/heads/master')

    (r['sub'] / 'a.txt').write_text('v2\n', encoding='utf-8')
    _git(r['sub'], 'add', 'a.txt')
    _git(r['sub'], 'commit', '-m', 'sub v2')
    sub_v2 = _rev(r['sub'])

    _git(r['sup'], 'add', 'ALCorpora')
    _git(r['sup'], 'commit', '-m', 'bump ALCorpora to v2')

    dry = _git(r['sup'], 'push', '--dry-run', 'github', 'master', check=False)
    assert dry.returncode != 0
    assert 'github/master' in dry.stderr
    assert sub_v2 in dry.stderr
    assert _rev(r['sub_github'], 'refs/heads/master') == sub_gh_before
    assert _rev(r['sub_origin'], 'refs/heads/master') == sub_orig_before
    assert _rev(r['sup_github'], 'refs/heads/master') == sup_gh_before

    normal = _git(r['sup'], 'push', 'github', 'master', check=False)
    assert normal.returncode != 0
    assert _rev(r['sub_github'], 'refs/heads/master') == sub_gh_before
    assert _rev(r['sub_origin'], 'refs/heads/master') == sub_orig_before
    assert _rev(r['sup_github'], 'refs/heads/master') == sup_gh_before


def test_push_to_github_with_opt_in_auto_pushes_submodule_to_matching_remote(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    orig_before = _rev(r['sub_origin'], 'refs/heads/master')

    (r['sub'] / 'a.txt').write_text('v2\n', encoding='utf-8')
    _git(r['sub'], 'add', 'a.txt')
    _git(r['sub'], 'commit', '-m', 'sub v2')
    sub_v2 = _rev(r['sub'])

    _git(r['sup'], 'add', 'ALCorpora')
    _git(r['sup'], 'commit', '-m', 'bump ALCorpora to v2')
    _git(
        r['sup'], 'push', 'github', 'master',
        env={'ALFORCE_AUTO_PUSH_SUBMODULES': '1'},
    )

    assert _rev(r['sub_github'], 'refs/heads/master') == sub_v2
    assert _rev(r['sub_origin'], 'refs/heads/master') == orig_before
    assert _rev(r['sup_github'], 'refs/heads/master') == _rev(r['sup'])


def test_skip_submodule_push_env_bypasses_check(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    sub_gh_before = _rev(r['sub_github'], 'refs/heads/master')

    (r['sub'] / 'a.txt').write_text('v2\n', encoding='utf-8')
    _git(r['sub'], 'add', 'a.txt')
    _git(r['sub'], 'commit', '-m', 'sub v2')
    _git(r['sup'], 'add', 'ALCorpora')
    _git(r['sup'], 'commit', '-m', 'bump ALCorpora to v2')

    res = _git(
        r['sup'], 'push', 'github', 'master',
        env={'ALFORCE_SKIP_SUBMODULE_PUSH': '1'},
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert _rev(r['sub_github'], 'refs/heads/master') == sub_gh_before
    assert _rev(r['sup_github'], 'refs/heads/master') == _rev(r['sup'])


def test_push_referencing_ancestor_does_not_rewind_remote(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    sub_v1 = _rev(r['sub'])

    # Advance submodule v2 and push directly to sub_github.
    (r['sub'] / 'a.txt').write_text('v2\n', encoding='utf-8')
    _git(r['sub'], 'add', 'a.txt')
    _git(r['sub'], 'commit', '-m', 'sub v2')
    sub_v2 = _rev(r['sub'])
    _git(r['sub'], 'push', 'github', 'master')

    # Superproject creates a branch still pointing at sub_v1 and pushes it.
    _git(r['sup'], 'checkout', '-b', 'older', 'HEAD')
    (r['sup'] / 'note.txt').write_text('older ref\n', encoding='utf-8')
    _git(r['sup'], 'add', 'note.txt')
    _git(r['sup'], 'commit', '-m', 'commit keeping sub v1')
    assert _git(r['sup'], 'ls-tree', 'HEAD', 'ALCorpora').stdout.split()[2] == sub_v1

    _git(r['sup'], 'push', 'github', 'older')
    assert _rev(r['sub_github'], 'refs/heads/master') == sub_v2
    assert _rev(r['sup_github'], 'refs/heads/older') == _rev(r['sup'])


def test_push_to_remote_missing_in_submodule_aborts(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    extra_sup = tmp_path / 'sup_extra.git'
    extra_sup.mkdir()
    _git(extra_sup, 'init', '--bare', '-b', 'master')
    _git(r['sup'], 'remote', 'add', 'extra', str(extra_sup))

    res = _git(r['sup'], 'push', 'extra', 'master', check=False)
    assert res.returncode != 0
    assert "has no remote named 'extra'" in res.stderr
    assert _git(extra_sup, 'show-ref', check=False).stdout.strip() == ''


def test_diverged_submodule_remote_refuses_without_force(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    sup_gh_before = _rev(r['sup_github'], 'refs/heads/master')

    # Push a diverging commit to sub_github from sub_seed.
    (r['sub_seed'] / 'other.txt').write_text('remote side\n', encoding='utf-8')
    _git(r['sub_seed'], 'add', 'other.txt')
    _git(r['sub_seed'], 'commit', '-m', 'remote diverge')
    remote_tip = _rev(r['sub_seed'])
    _git(r['sub_seed'], 'push', 'github', 'master')

    # Commit a different change in superproject's submodule checkout.
    (r['sub'] / 'local.txt').write_text('local side\n', encoding='utf-8')
    _git(r['sub'], 'add', 'local.txt')
    _git(r['sub'], 'commit', '-m', 'local diverge')
    _git(r['sup'], 'add', 'ALCorpora')
    _git(r['sup'], 'commit', '-m', 'bump diverged ALCorpora')

    res = _git(
        r['sup'], 'push', 'github', 'master',
        env={'ALFORCE_AUTO_PUSH_SUBMODULES': '1'},
        check=False,
    )
    assert res.returncode != 0
    assert 'fast-forward only' in res.stderr
    assert _rev(r['sub_github'], 'refs/heads/master') == remote_tip
    assert _rev(r['sup_github'], 'refs/heads/master') == sup_gh_before


def test_delete_remote_branch_skips_submodule_push(tmp_path: Path) -> None:
    r = _setup_repos(tmp_path)
    _git(r['sup'], 'checkout', '-b', 'temp-br')
    _git(r['sup'], 'push', 'github', 'temp-br')
    assert _rev(r['sup_github'], 'refs/heads/temp-br') == _rev(r['sup'])

    res = _git(r['sup'], 'push', 'github', '--delete', 'temp-br', check=False)
    assert res.returncode == 0, res.stderr
    assert _git(r['sup_github'], 'ls-remote', '--heads', str(r['sup_github']), 'temp-br').stdout.strip() == ''
