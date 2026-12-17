"""Cancellation must never discard changes without an ownership baseline."""
import subprocess

import pytest
from temporalio.exceptions import CancelledError

from orch.unit import reconcile_crash, run_unit


def git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True).stdout


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, 'init', '-q')
    git(tmp_path, 'config', 'user.email', 'test@example.com')
    git(tmp_path, 'config', 'user.name', 'Test')
    for name in ('src/owned', 'src/existing', 'scripts_v2/unrelated'):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text('base\n')
    git(tmp_path, 'add', '.')
    git(tmp_path, 'commit', '-qm', 'baseline')
    return tmp_path


def test_no_orphan_does_not_rollback(repo):
    (repo / 'scripts_v2/unrelated').write_text('user edit\n')
    git(repo, 'add', 'scripts_v2/unrelated')
    before = git(repo, 'diff', '--cached')
    result = reconcile_crash(repo, repo / '.alforce/state.db')
    assert result['salvage_patch'] == ''
    assert git(repo, 'diff', '--cached') == before
    assert (repo / 'scripts_v2/unrelated').read_text() == 'user edit\n'


def test_cancel_preserves_existing_and_unrelated_changes(repo):
    (repo / 'src/existing').write_text('pre-existing\n')
    (repo / 'scripts_v2/unrelated').write_text('staged user edit\n')
    git(repo, 'add', 'scripts_v2/unrelated')
    index = git(repo, 'show', ':scripts_v2/unrelated')
    (repo / 'scripts_v2/unrelated').write_text('unstaged user edit\n')

    def cancel(handle):
        (repo / 'src/owned').write_bytes(b'agent\0binary\n')
        git(repo, 'add', 'src/owned')
        (repo / 'src/new').write_text('new agent work\n')
        raise CancelledError()

    with pytest.raises(CancelledError):
        run_unit('cancel', cancel, kind='tdd_agent_fix', repo_root=repo,
                 db_path=repo / '.alforce/state.db')
    assert (repo / 'src/owned').read_text() == 'base\n'
    assert (repo / 'src/existing').read_text() == 'pre-existing\n'
    assert (repo / 'src/new').read_text() == 'new agent work\n'
    assert git(repo, 'show', ':scripts_v2/unrelated') == index
    assert (repo / 'scripts_v2/unrelated').read_text() == 'unstaged user edit\n'
    assert b'GIT binary patch' in next((repo / '.alforce/salvage').glob('*.patch')).read_bytes()


def test_crash_uses_persisted_baseline_and_preserves_dirty_paths(repo):
    from orch.unit import _capture_rollback_baseline
    from edd.store import Store

    (repo / 'src/existing').write_text('existing\n')
    _capture_rollback_baseline(repo, 'orphan', 'tdd_agent_fix')
    (repo / 'src/owned').write_text('agent\n')
    (repo / 'scripts_v2/unrelated').write_text('user\n')
    with Store(repo / '.alforce/state.db') as store:
        store.units.start('orphan', kind='tdd_agent_fix')
    result = reconcile_crash(repo, repo / '.alforce/state.db')
    assert result['aborted_units'] == ['orphan']
    assert (repo / 'src/owned').read_text() == 'base\n'
    assert (repo / 'src/existing').read_text() == 'existing\n'
    assert (repo / 'scripts_v2/unrelated').read_text() == 'user\n'


@pytest.mark.parametrize('scenario', ['missing', 'head_changed', 'active', 'unknown'])
def test_crash_without_safe_ownership_only_salvages(repo, scenario):
    from orch.unit import _capture_rollback_baseline
    from edd.store import Store

    if scenario != 'missing':
        _capture_rollback_baseline(repo, 'orphan', 'unknown' if scenario == 'unknown' else 'tdd_agent_fix')
    if scenario == 'head_changed':
        git(repo, 'commit', '--allow-empty', '-qm', 'new head')
    (repo / 'src/owned').write_text('must survive\n')
    git(repo, 'add', 'src/owned')
    before = git(repo, 'diff', '--cached')
    with Store(repo / '.alforce/state.db') as store:
        store.units.start('orphan', kind='tdd_agent_fix')
    result = reconcile_crash(repo, repo / '.alforce/state.db',
                             active_unit_keys=['active'] if scenario == 'active' else [])
    assert result['salvage_patch']
    assert git(repo, 'diff', '--cached') == before
    assert (repo / 'src/owned').read_text() == 'must survive\n'


def test_subprocess_cancel_uses_unit_baseline(repo):
    import sys

    def cancel_line(line):
        raise CancelledError()

    def body(handle):
        handle.run_subprocess(
            [sys.executable, '-c',
             "from pathlib import Path; import time; Path('src/owned').write_text('agent'); "
             "print('ready', flush=True); time.sleep(30)"],
            cwd=repo, on_line=cancel_line, grace_s=0,
        )

    with pytest.raises(CancelledError):
        run_unit('subprocess', body, kind='tdd_agent_fix', repo_root=repo,
                 db_path=repo / '.alforce/state.db')
    assert (repo / 'src/owned').read_text() == 'base\n'
    assert len(list((repo / '.alforce/salvage').glob('*.patch'))) == 1


def test_dry_run_preserves_orphan_state_and_tree(repo):
    from orch.unit import _capture_rollback_baseline
    from edd.store import Store

    _capture_rollback_baseline(repo, 'orphan', 'tdd_agent_fix')
    (repo / 'src/owned').write_text('agent\n')
    with Store(repo / '.alforce/state.db') as store:
        store.units.start('orphan', kind='tdd_agent_fix')
    result = reconcile_crash(repo, repo / '.alforce/state.db', dry_run=True)
    assert result['salvage_patch']
    assert not (repo / '.alforce/salvage').exists()
    assert (repo / 'src/owned').read_text() == 'agent\n'
    with Store(repo / '.alforce/state.db') as store:
        assert store.units.get('orphan')['status'] == 'running'


@pytest.mark.parametrize('kind', ['et_agent', 'tdd_repair_test'])
def test_restore_only_changed_owned_paths(repo, kind, monkeypatch):
    from orch import unit

    (repo / 'tests').mkdir()
    for name in ('changed', 'untouched'):
        (repo / 'tests' / name).write_text('original')
    git(repo, 'add', 'tests')
    git(repo, 'commit', '-qm', 'test fixture')
    restored = []
    original_git = unit._git

    def recording_git(root, *args):
        if 'restore' in args:
            restored.extend(args[args.index('--') + 1:])
        return original_git(root, *args)

    monkeypatch.setattr(unit, '_git', recording_git)

    def cancel(handle):
        (repo / 'tests/changed').write_text('modified')
        (repo / 'src/owned').write_text('outside scope')
        raise CancelledError()

    with pytest.raises(CancelledError):
        run_unit('cancel', cancel, kind=kind, repo_root=repo, db_path=repo / '.alforce/state.db')
    assert restored == ['tests/changed']
    assert (repo / 'tests/changed').read_text() == 'original'
    assert (repo / 'src/owned').read_text() == 'outside scope'


def test_fresh_store_backfills_only_new_commits(repo):
    from edd.store import Store
    from alforce_cli import build_parser

    path = repo / '.alforce/state.db'
    git(repo, 'commit', '--allow-empty', '-qm', 'old\n\nALForce-Unit: fix:old')
    parser = build_parser()
    args = parser.parse_args(['db', 'init', '--repo-root', str(repo)])
    assert args.func(args) == 0
    git(repo, 'commit', '--allow-empty', '-qm', 'new\n\nALForce-Unit: fix:new')
    assert args.func(args) != 0
    result = reconcile_crash(repo, path)
    assert result['backfilled_units'] == ['fix:new']
    with Store(path) as db:
        assert db.units.get('fix:old') is None
        assert db.units.get('fix:new')['status'] == 'completed'
