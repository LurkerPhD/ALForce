"""git_commit must commit ONLY the paths it is given.

Before this the helper did ``git add <paths>`` then a bare ``git commit``,
which takes the WHOLE index — a file that was already staged (by a human,
another job, or a stray agent step) rode into the commit.  The TDD flow
stages src/ and test files in separate steps and relies on one-commit-one-
layer, so a commit that sweeps unrelated staged entries breaks that.

Run:  python3 -m pytest scripts_v2/tests/test_git_commit_scope.py -q
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))
from git_utils import git_commit  # noqa: E402


def _git(root, *args):
    return subprocess.run(['git', '-C', str(root), *args],
                          capture_output=True, text=True)


def test_commit_includes_only_its_paths_not_preexisting_staged(tmp_path):
    """An unrelated file staged before the commit must stay staged — not be
    swept into the commit."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t.t')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'fix.py').write_text('fixed')
    (tmp_path / 'peer.txt').write_text('someone else staged this')
    _git(tmp_path, 'add', 'peer.txt')            # pre-existing staged entry

    rc, out = git_commit(tmp_path, ['src/fix.py'], 'fix: x')
    assert rc == 0, out
    committed = _git(tmp_path, 'show', '--name-only', '--format=',
                     'HEAD').stdout.split()
    assert committed == ['src/fix.py']           # ONLY the declared path
    # peer.txt is still staged, not committed
    staged = _git(tmp_path, 'diff', '--cached', '--name-only').stdout.split()
    assert staged == ['peer.txt']


def test_index_added_is_an_extra_view_not_a_replacement(tmp_path):
    """`index_added` must be an ADDITIONAL view.  Moving index A/R/C out of
    the original `staged` bucket (and out of `all`) broke callers such as
    et_verify_a, which reads `staged` to reject an agent staging src/.  A
    staged src add must still appear in `staged` and in `all`."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))
    from git_utils import git_status
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t.t')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src' / 'unexpected.py').write_text('y')
    _git(tmp_path, 'add', 'src/unexpected.py')

    st = git_status(tmp_path)
    assert 'src/unexpected.py' in st['index_added']   # extra view
    assert 'src/unexpected.py' in st['staged']         # original view kept
    assert 'src/unexpected.py' in st['all']


def test_git_status_reads_paths_unquoted(tmp_path):
    """`git status --porcelain` QUOTES non-ASCII paths (e.g.
    `"tests/gap_\\346\\225\\260.f90"`) under core.quotePath.  The paths must be
    returned UNQUOTED so a caller's ``startswith('tests/')`` matches — the
    new-test guard depends on it."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t.t')
    _git(tmp_path, 'config', 'user.name', 't')
    _git(tmp_path, 'config', 'core.quotePath', 'true')
    (tmp_path / 'README').write_text('x')
    _git(tmp_path, 'add', 'README')
    _git(tmp_path, '-c', 'user.email=t@t.t', '-c', 'user.name=t',
         'commit', '-qm', 'base')
    (tmp_path / 'tests').mkdir()
    name = 'tests/gap_数组.f90'
    (tmp_path / name).write_text('program p\nend\n')

    from git_utils import git_status
    st = git_status(tmp_path, ['tests'])
    assert name in st['untracked'], st['untracked']
    assert not any('"' in p for p in st['untracked'])


def test_git_status_rename_record_not_split(tmp_path):
    """`-z` prints a rename as two NUL fields (`R  new\\0old\\0`); the original
    path must be skipped, not parsed as a record of its own (`old.txt` would
    otherwise surface as the bogus path `.txt`)."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t.t')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'old.txt').write_text('a')
    _git(tmp_path, 'add', 'old.txt')
    _git(tmp_path, '-c', 'user.email=t@t.t', '-c', 'user.name=t',
         'commit', '-qm', 'base')
    _git(tmp_path, 'mv', 'old.txt', 'new.txt')

    from git_utils import git_status
    st = git_status(tmp_path)
    assert 'new.txt' in st['staged']
    assert 'new.txt' in st['index_added']
    assert '.txt' not in st['all'] and 'old.txt' not in st['all']


def test_automation_preserves_unit_and_adds_one_attribution(tmp_path):
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 'test@example.com')
    _git(tmp_path, 'config', 'user.name', 'Test')
    attribution = 'Co-Authored-By: Claude Code <noreply@anthropic.com>'
    unit = 'ALForce-Unit: tdd:commit:sample:1'
    for extra in ('', '\n' + attribution):
        (tmp_path / 'sample').write_text(unit + extra)
        rc, out = git_commit(tmp_path, ['sample'], 'fix: sample\n\n' + unit + extra)
        assert rc == 0, out
        lines = _git(tmp_path, 'log', '-1', '--format=%B').stdout.splitlines()
        assert unit in lines
        assert lines.count(attribution) == 1


def test_failed_commit_unstages_only_newly_added_paths(tmp_path):
    """A pre-commit rejection must not leave newly added files stranded in stage."""
    _git(tmp_path, 'init', '-q')
    _git(tmp_path, 'config', 'user.email', 't@t.t')
    _git(tmp_path, 'config', 'user.name', 't')
    (tmp_path / 'base.txt').write_text('base\n')
    _git(tmp_path, 'add', 'base.txt')
    _git(tmp_path, 'commit', '-qm', 'base')

    (tmp_path / 'peer.txt').write_text('pre-staged\n')
    _git(tmp_path, 'add', 'peer.txt')

    hook = tmp_path / '.git' / 'hooks' / 'pre-commit'
    hook.write_text('#!/bin/sh\necho hook fail >&2\nexit 1\n')
    hook.chmod(0o755)

    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests' / 'gap_bad.py').write_text('l = 1\n')

    rc, _out = git_commit(tmp_path, ['tests/gap_bad.py'], 'gap: bad')
    assert rc != 0
    staged = _git(tmp_path, 'diff', '--cached', '--name-only').stdout.split()
    assert staged == ['peer.txt']
    untracked = _git(tmp_path, 'ls-files', '--others', '--exclude-standard').stdout.split()
    assert 'tests/gap_bad.py' in untracked
