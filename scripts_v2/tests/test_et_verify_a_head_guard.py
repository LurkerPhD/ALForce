"""et_verify_a HEAD guard tests: the error-to-test agent must never move
git HEAD.  If it commits the gap test itself, the script's et_collect_tests
only sees untracked files and reports "no gap test found" forever (observed:
SURFACE_FIT extraction loop retrying "第 N 次尝试").  The guard detects the
HEAD move and does a MIXED reset back to the fix-attempt baseline so the
agent's test files become untracked again and get collected by
et_collect_tests / committed by et_commit.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.mod import FlowCtx, NEXT  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


def _git(root, *args, check=False):
    return subprocess.run(['git', '-C', str(root), *args],
                          capture_output=True, text=True, check=check)


def _head(root):
    return _git(root, 'rev-parse', 'HEAD').stdout.strip()


def _new_ctx(tmp_project):
    ctx = FlowCtx(args=fake_args(), root=tmp_project,
                  todo_path=tmp_project / 'todo_v2.yml')
    return ctx


def test_et_verify_a_recovers_agent_commit(tmp_project, monkeypatch):
    """Agent commits a gap test directly → guard un-commits it (mixed reset);
    the file is untracked again, no protected paths touched → NEXT."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    # agent "commits" its own gap test
    test_file = tmp_project / 'tests/e2e_single/gap_foo.f'
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text('program main\nend\n')
    _git(tmp_project, 'add', 'tests/e2e_single/gap_foo.f', check=True)
    _git(tmp_project, 'commit', '-m', 'gap: foo', check=True)
    assert _head(tmp_project) != head_before

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    assert et.et_verify_a(ctx) == NEXT

    # HEAD restored to baseline and the test is untracked again (collectable)
    assert _head(tmp_project) == head_before
    assert 'tests/e2e_single/gap_foo.f' in _git(
        tmp_project, 'status', '--porcelain', '--untracked-files=all').stdout


def test_et_verify_a_no_head_move_passes(tmp_project, monkeypatch):
    """A clean agent run (untracked test, no commit) is untouched → NEXT."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    test_file = tmp_project / 'tests/e2e_single/gap_bar.f'
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text('program main\nend\n')

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    assert et.et_verify_a(ctx) == NEXT
    assert _head(tmp_project) == head_before
    assert 'tests/e2e_single/gap_bar.f' in _git(
        tmp_project, 'status', '--porcelain', '--untracked-files=all').stdout


def test_et_verify_a_agent_commit_plus_src_mod_is_still_rejected(
        tmp_project, monkeypatch):
    """If the agent committed src/ too, the mixed reset surfaces it and the
    normal src/ check still rejects → RETRY (rollback path preserved)."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    # agent commits a test AND a src/ change
    test_file = tmp_project / 'tests/e2e_single/gap_baz.f'
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text('program main\nend\n')
    src_file = tmp_project / 'src/lowering/unit_hir.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('x = 1\n')
    _git(tmp_project, 'add', 'tests/e2e_single/gap_baz.f',
         'src/lowering/unit_hir.py', check=True)
    _git(tmp_project, 'commit', '-m', 'gap: baz', check=True)

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    assert et.et_verify_a(ctx) == 'retry'

    # HEAD restored; src/ change is now visible (dirty) for the rollback path
    assert _head(tmp_project) == head_before
    assert 'src/lowering/unit_hir.py' in _git(
        tmp_project, 'status', '--porcelain', '--untracked-files=all').stdout


class fake_args:
    agent = None
