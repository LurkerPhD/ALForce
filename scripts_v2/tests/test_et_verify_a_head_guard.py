"""et_verify_a HEAD guard tests: the error-to-test agent must never move
git HEAD.  If it commits the gap test itself, the script's et_collect_tests
only sees untracked files and reports "no gap test found" forever (observed:
SURFACE_FIT extraction loop retrying "第 N 次尝试").  The guard detects the
HEAD move and does a MIXED reset back to the fix-attempt baseline so the
agent's test files become untracked again and get collected by
et_collect_tests / committed by et_commit.
"""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.mod import FlowCtx, NEXT  # noqa: E402
from edd.modules import error_to_test_mods as et  # noqa: E402


def _git(root, *args, check=False):
    # Strip inherited GIT_* vars (GIT_INDEX_FILE / GIT_DIR leak into
    # subprocesses when the pre-commit hook runs this suite inside a
    # `git commit`, redirecting `git -C <tmp>` to the host repo's index).
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('GIT_')}
    return subprocess.run(['git', '-C', str(root), *args],
                          capture_output=True, text=True, check=check, env=env)


def _head(root):
    return _git(root, 'rev-parse', 'HEAD').stdout.strip()


def _new_ctx(tmp_project):
    ctx = FlowCtx(args=fake_args(), root=tmp_project,
                  todo_path=tmp_project / '.alforce/state.db')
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

    # HEAD restored.  The mixed reset surfaced the src/ change (that is how the
    # guard saw it and rejected), and the rejection then ROLLS IT BACK: the file
    # the agent added under src/ is untracked, which ``git checkout -- src/``
    # never touches, so the rollback removes it explicitly.  Left in place it
    # would fail the next attempt instead of that attempt's own work.
    assert _head(tmp_project) == head_before
    status = _git(tmp_project, 'status', '--porcelain', '--untracked-files=all').stdout
    assert 'src/lowering/unit_hir.py' not in status
    assert not (tmp_project / 'src/lowering/unit_hir.py').exists()


def test_et_verify_a_script_author_commit_not_reset(tmp_project, monkeypatch):
    """HEAD advanced by a script-authored ('/agent') commit — e.g. a parallel
    tdd job's et_commit — is a legitimate concurrent commit, NOT the
    error-to-test agent's unauthorized commit.  The guard must leave HEAD
    untouched (no reset), so the other job's work survives."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    # script-style commit with author 'Lurker/claude' (has '/' separator)
    script_file = tmp_project / 'tests/e2e_single/gap_script.f'
    script_file.parent.mkdir(parents=True, exist_ok=True)
    script_file.write_text('program main\nend\n')
    _git(tmp_project, 'add', 'tests/e2e_single/gap_script.f', check=True)
    _git(tmp_project, '-c', 'user.name=Lurker/claude',
         'commit', '-m', 'gap: script made', check=True)
    head_now = _head(tmp_project)
    assert head_now != head_before

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    assert et.et_verify_a(ctx) == NEXT

    # HEAD NOT reset — the script's commit survives
    assert _head(tmp_project) == head_now
    assert 'tests/e2e_single/gap_script.f' not in _git(
        tmp_project, 'status', '--porcelain', '--untracked-files=all').stdout


def test_et_verify_a_non_ancestor_not_reset(tmp_project, monkeypatch):
    """HEAD moved but the baseline is NOT an ancestor (branch switched /
    rebased while the agent ran).  Resetting to head_before would discard the
    deliberate change of base — the guard must leave HEAD untouched."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    # commit on the baseline branch
    test_file = tmp_project / 'tests/e2e_single/gap_rebase.f'
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text('program main\nend\n')
    _git(tmp_project, 'add', 'tests/e2e_single/gap_rebase.f', check=True)
    _git(tmp_project, 'commit', '-m', 'agent commit', check=True)

    # orphan a NEW branch so head_before shares no ancestor with the new HEAD:
    # checkout --orphan resets index/worktree but keeps files; commit there.
    _git(tmp_project, 'checkout', '--orphan', 'rebase-sim', check=True)
    _git(tmp_project, 'add', '-A', check=True)
    _git(tmp_project, 'commit', '-m', 'different base', check=True)
    head_now = _head(tmp_project)
    assert head_now != head_before

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    # non-ancestor → no reset; the orphaned branch retains the test file as
    # a committed path (not untracked), so et_collect_tests would not collect
    # it — but the guard correctly leaves HEAD alone and the protected-path
    # checks pass (no src/ mods), so the flow proceeds as NEXT.  The important
    # assertion is that HEAD was NOT reset to head_before.
    assert et.et_verify_a(ctx) == NEXT
    assert _head(tmp_project) == head_now


class fake_args:
    agent = None


def test_et_verify_a_rejects_staged_src_add(tmp_project, monkeypatch):
    """An agent that ``git add``s a NEW src/ file (no commit) must be
    rejected.  ``et_verify_a`` reads ``staged['src']`` to catch this; if the
    shared ``git_status`` classification stops putting index-added files in
    ``staged``, the guard goes blind and returns NEXT."""
    monkeypatch.setattr(et, 'PROJECT_ROOT', tmp_project)
    _git(tmp_project, 'commit', '--allow-empty', '-m', 'init', check=True)
    head_before = _head(tmp_project)

    src_file = tmp_project / 'src/unexpected.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('y\n')
    _git(tmp_project, 'add', 'src/unexpected.py', check=True)

    ctx = _new_ctx(tmp_project)
    ctx.head_before = head_before
    assert et.et_verify_a(ctx) == 'retry'
