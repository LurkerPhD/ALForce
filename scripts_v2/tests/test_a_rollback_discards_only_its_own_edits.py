"""An abandoned attempt may only roll back ITS OWN src/ edits.

The TDD flow's give-up branch rolled back every dirty file under ``src/``:

    dirty = modified['src'] + deleted['src']
    git_checkout(ctx.root, list(dirty))

Measured, 016-json-fortran (2026-10-08).  Stem ``src/json_file_module.F90``
was fixed and verified (``gap_defined_operator_dotted_name`` PASSed on all
four configs; the attempt's report said ``conclusion: fixed`` with ten
``files_changed``), but its ``fix:`` commit was REFUSED by the layer-architecture
pre-commit hook, and ``commit_src`` only warns and continues — so the fix sat
uncommitted in the worktree.  Twelve minutes later the next stem's abandoned
attempt ran the line above and destroyed it, along with two more rounds of
work (three checkouts in the log: 17:14:04, 17:21:01, 17:31:54).  The run
printed a WARN and carried on; nothing failed, nothing was reported.

A rollback is only ever meant to discard the CURRENT attempt's leftovers.  A
file the attempt never declared is somebody else's work — another stem's
verified fix waiting to be committed — and discarding it is data loss.

So the decision is separated from the checkout, and it is conservative in the
one direction that matters: with no declaration, NOTHING may be rolled back.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules.tdd_mods import src_rollback_plan  # noqa: E402


def test_only_the_attempts_own_files_are_rolled_back():
    dirty = ['src/a.py', 'src/b.py', 'src/c.py']
    rollback, foreign = src_rollback_plan(dirty, ['src/a.py', 'src/c.py'])
    assert rollback == ['src/a.py', 'src/c.py']
    assert foreign == ['src/b.py']


def test_an_undeclared_dirty_file_is_never_rolled_back():
    """The measured case: the dirty file is a PREVIOUS stem's fix.

    The attempt changed nothing (that is why it is being abandoned), so its
    declaration is empty — and every dirty file belongs to someone else."""
    dirty = ['src/hir/defined_operator.py', 'src/parser/parser.py']
    rollback, foreign = src_rollback_plan(dirty, [])
    assert rollback == [], rollback
    assert foreign == dirty, foreign


def test_no_declaration_at_all_rolls_back_nothing():
    """``None`` (no report) must behave like the empty declaration — the
    conservative reading, since an unattributed file cannot be shown to be
    this attempt's."""
    dirty = ['src/a.py']
    rollback, foreign = src_rollback_plan(dirty, None)
    assert rollback == []
    assert foreign == dirty


def test_clean_tree_is_a_no_op():
    rollback, foreign = src_rollback_plan([], ['src/a.py'])
    assert rollback == [] and foreign == []


def test_a_declaration_naming_nothing_dirty_is_not_a_rollback():
    rollback, foreign = src_rollback_plan(['src/b.py'], ['src/a.py'])
    assert rollback == [] and foreign == ['src/b.py']


def _mk_repo(tmp_path):
    """A one-commit repo with ``src/a.py`` tracked."""
    import subprocess
    repo = tmp_path / 'r'
    (repo / 'src').mkdir(parents=True)
    (repo / 'src' / 'a.py').write_text('orig\n')

    def run(*a):
        subprocess.run(['git', *a], cwd=repo, check=True,
                       capture_output=True)
    run('init', '-q')
    run('config', 'user.email', 't@t')
    run('config', 'user.name', 't')
    run('add', '-A')
    run('commit', '-qm', 'init')
    return repo


def test_rollback_clears_a_STAGED_change_too(tmp_path):
    """A rollback must clear the INDEX, not only the working tree.

    The error-to-test guard rolls back when it sees ``staged['src']`` dirty.
    Plain ``git checkout -- <paths>`` restores the working tree but leaves the
    index as it was, so a staged src/ change survives the rollback, the guard
    sees it again next round, and the loop spins until max_iter (measured
    2026-10-14).  ``git checkout HEAD -- <paths>`` restores both.
    """
    from util.git_utils import git_checkout, git_status
    repo = _mk_repo(tmp_path)
    (repo / 'src' / 'a.py').write_text('staged\n')
    _git(repo, 'add', 'src/a.py')
    (repo / 'src' / 'a.py').write_text('worktree\n')   # MM: staged + worktree

    git_checkout(repo, ['src/'])

    assert git_status(repo)['all'] == []
    assert (repo / 'src' / 'a.py').read_text() == 'orig\n'


def _git(repo, *a):
    import subprocess
    subprocess.run(['git', *a], cwd=repo, check=True, capture_output=True)
