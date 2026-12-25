#!/usr/bin/env python3
"""Single-point git / repo-state operations shared by edd_loop.py and tdd_loop.py.

Every git subprocess call in the workflow scripts routes through this module so
the porcelain parsing, commit plumbing, and mtime-based change detection live in
exactly one place.

Conventions:
  * All functions take an explicit *cwd* (the repo root) — never implicit.
  * List-returning functions return ``[]`` rather than None.
  * commit helpers return ``(returncode, output)`` so callers decide messaging.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def git(cwd: Path | str, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    """Run ``git <args>`` in *cwd*; returns the CompletedProcess."""
    return subprocess.run(['git', *args], capture_output=True, text=True,
                          cwd=str(cwd), check=check)


def git_config_user_name(cwd: Path | str) -> str:
    """Return ``git config user.name`` (empty string if unset)."""
    return git(cwd, 'config', 'user.name').stdout.strip()


def git_head(cwd: Path | str) -> str:
    """Return the current HEAD sha (empty if the repo has no commits yet)."""
    return git(cwd, 'rev-parse', 'HEAD').stdout.strip()


def git_is_ancestor(cwd: Path | str, ancestor: str, rev: str) -> bool:
    """True if *ancestor* is an ancestor of (or equal to) *rev*.

    ``git merge-base --is-ancestor`` exits 0 on ancestor, 1 otherwise; with
    ``check=False`` the CompletedProcess carries that code instead of
    raising, so the function never raises on a non-ancestor relationship.
    """
    return git(cwd, 'merge-base', '--is-ancestor', ancestor,
               rev).returncode == 0


def git_log_authors(cwd: Path | str, rev_a: str, rev_b: str) -> list[str]:
    """Author names of commits in ``rev_a..rev_b`` (empty if none)."""
    r = git(cwd, 'log', '--pretty=%an', f'{rev_a}..{rev_b}')
    return [line for line in r.stdout.splitlines() if line.strip()]


# ── Clean / dirty checks ─────────────────────────────────────

def git_status(cwd: Path | str, paths: list[str] | None = None) -> dict:
    """Parsed ``git status --porcelain -z --untracked-files=all``.

    Returns ``{'modified', 'untracked', 'deleted', 'staged', 'index_added',
    'all'}`` — flat relative paths.  *paths* restricts the query to those
    prefixes (e.g. ``['src/', 'tests/']``).

    ``--untracked-files=all`` lists untracked FILES individually instead of
    collapsing a wholly-untracked directory into one ``dir/`` entry — callers
    that identify files by path (e.g. gap-test names) need the individual paths.

    ``-z`` (NUL-delimited) makes git emit paths RAW and UNQUOTED.  Without it,
    a path with non-ASCII bytes is printed under C-style quoting when
    ``core.quotePath`` is on — ``"tests/gap_\\346\\225\\260.f90"`` — and every
    ``startswith('tests/')`` check silently misses it.  With ``-z`` the record
    is ``XY <path>\\0`` so the path is the raw bytes after the 3-char prefix.
    """
    args = ['status', '--porcelain', '-z', '--untracked-files=all']
    if paths:
        args += ['--'] + paths
    r = git(cwd, *args)
    modified, untracked, deleted, staged, index_added = [], [], [], [], []
    # ``-z`` records are NUL-delimited; a rename/copy record is followed by a
    # SECOND NUL field (the original path), which must be skipped or it would
    # be misread as a record of its own (``old.txt`` → path ``.txt``).
    records = r.stdout.split('\0')
    i = 0
    while i < len(records):
        record = records[i]
        i += 1
        if not record:
            continue
        xy = record[:2]
        path = record[3:]
        if xy[0] in ('R', 'C'):
            i += 1                       # skip the original-path field
        if xy == '??':
            untracked.append(path)
            continue
        # Index-added: the X column says the file is ADDED (or renamed/copied)
        # relative to HEAD.  This is an ADDITIONAL view only — it does not
        # change the original `staged`/`all` classification below (callers
        # such as et_verify_a read `staged` to reject an agent staging src/,
        # and that must keep working).  It exists so the new-test guard can
        # tell "a brand new file this attempt staged" from "an existing file
        # modified": ``git add newtest`` then edit it is porcelain ``AM``
        # (index A, worktree M), and the worktree M must not hide the index A.
        if xy[0] in ('A', 'R', 'C'):
            index_added.append(path)
        # Original classification, unchanged: worktree-mode M → modified;
        # index-space D → deleted; anything else → staged.
        if 'M' in xy[1]:
            modified.append(path)
        elif xy[0] == ' ' and xy[1] == 'D':
            deleted.append(path)
        else:
            staged.append(path)
    return {
        'modified': modified, 'untracked': untracked,
        'deleted': deleted, 'staged': staged, 'index_added': index_added,
        'all': modified + untracked + deleted + staged,
    }


def git_dirty(cwd: Path | str, paths: list[str] | None = None) -> list[str]:
    """Dirty files (modified/untracked/deleted) under *paths*."""
    st = git_status(cwd, paths)
    return st['modified'] + st['untracked'] + st['deleted']


def git_is_clean(cwd: Path | str, paths: list[str] | None = None) -> bool:
    """True if *paths* have no modified/untracked/deleted files."""
    return not git_dirty(cwd, paths)


# ── Diff queries ─────────────────────────────────────────────

def git_diff_names(cwd: Path | str, paths: list[str] | None = None,
                   staged: bool = False, filters: str | None = None) -> list[str]:
    """Files changed under *paths* via ``git diff --name-only``.

    staged=True → ``--cached``; filters e.g. 'A' → ``--diff-filter=A``.
    """
    args = ['diff']
    if staged:
        args.append('--cached')
    args.append('--name-only')
    if filters:
        args.append(f'--diff-filter={filters}')
    if paths:
        args += ['--'] + paths
    r = git(cwd, *args)
    return [line for line in r.stdout.splitlines() if line.strip()]


# ── Reset / restore ──────────────────────────────────────────

def git_checkout(cwd: Path | str, paths: list[str]) -> None:
    """Discard ALL changes to *paths* — worktree AND index.

    ``git checkout HEAD -- <paths>`` restores both the index and the working
    tree to HEAD.  Plain ``git checkout -- <paths>`` restores only the working
    tree, so a change that was already STAGED survives it — which is what made
    the error-to-test guard loop forever: a previous tdd ``commit_src`` that
    failed (blocked by a static pre-commit gate, and ``commit_src`` only warns)
    left its ``src/`` edits staged; the guard saw ``staged['src']`` dirty,
    rolled back with ``git checkout -- src/``, the staged entries remained, and
    the next attempt hit the identical verdict until ``max_iter`` was spent
    (016-json-fortran, 2026-10-14).  A rollback must clear what it reports.
    """
    git(cwd, 'checkout', 'HEAD', '--', *paths)


def git_reset_soft(cwd: Path | str, rev: str) -> None:
    """``git reset --soft <rev>`` — uncommit but keep file changes."""
    git(cwd, 'reset', '--soft', rev)


def git_reset_mixed(cwd: Path | str, rev: str) -> None:
    """``git reset --mixed <rev>`` — uncommit, unstage, keep file changes.

    New files committed on top of *rev* become untracked again (soft reset
    would leave them staged), which is what callers that collect untracked
    files (e.g. error-to-test et_collect_tests) need after undoing an
    agent's unauthorized commit.
    """
    git(cwd, 'reset', '--mixed', rev)


def git_restore_staged_deletes_present_on_disk(
    cwd: Path | str,
    paths: list[str] | None = None,
) -> list[str]:
    """Restore index entries for staged deletions whose files still exist on disk.

    A bare ``git read-tree`` or ``git rm --cached`` drops tracked entries from
    ``.git/index`` while leaving the working tree intact, making ``git status``
    report them as staged ``D`` plus untracked ``??``.  This helper is strictly
    index-only (``git read-tree HEAD`` or ``git reset -q HEAD -- ...``) so
    uncommitted edits in the working tree are preserved.  Real deletions where
    the file is absent from disk are left untouched.
    """
    root = Path(cwd)
    if git(root, 'rev-parse', '--verify', '-q', 'HEAD').returncode != 0:
        return []
    args = ['diff', '--cached', '--name-only', '--diff-filter=D', '-z']
    if paths:
        args += ['--', *paths]
    r = git(root, *args)
    if r.returncode != 0:
        return []
    staged_del = [p for p in r.stdout.split('\0') if p]
    if not staged_del:
        return []
    present = [p for p in staged_del if (root / p).exists() or (root / p).is_symlink()]
    if not present:
        return []
    if paths is None and not git(root, 'ls-files').stdout.strip():
        if git(root, 'read-tree', 'HEAD').returncode != 0:
            return []
        return present
    restored: list[str] = []
    for i in range(0, len(present), 200):
        chunk = present[i:i + 200]
        if git(root, 'reset', '-q', 'HEAD', '--', *chunk).returncode == 0:
            restored.extend(chunk)
    return restored


# ── Staging / commit ─────────────────────────────────────────

def git_add(cwd: Path | str, paths: list[str]) -> None:
    """``git add -- <paths>`` (no-op if *paths* empty)."""
    if paths:
        git(cwd, 'add', '--', *paths)


def git_commit(cwd: Path | str, paths: list[str], message: str,
               author: str | None = None) -> tuple[int, str]:
    """Stage *paths* and commit them, and ONLY them.

    *author* (e.g. ``'lurker/opencode'``) overrides ``user.name`` for this one
    commit via ``-c user.name=...``.  Returns ``(returncode, output)``.

    ``git commit --only -- <paths>`` commits exactly *paths* regardless of
    what else is already staged: a bare ``git commit`` after ``git add`` takes
    the WHOLE index, so a file staged by another step (or a stray ``git add``)
    would ride into this commit.  The TDD flow commits src/ and test files in
    separate steps (one-commit-one-layer), so a commit that sweeps unrelated
    staged entries breaks that contract — ``--only`` keeps the index clean.
    """
    if not paths:
        return 1, 'no paths supplied for commit'
    # Track which paths were not staged before so a rejected commit leaves the
    # index as it found it rather than stranding newly staged files in it.
    prior_staged = set(
        git(cwd, 'diff', '--cached', '--name-only', '--', *paths).stdout.splitlines()
    )
    newly_staged = [p for p in paths if p not in prior_staged]
    added = git(cwd, 'add', '--', *paths)
    if added.returncode:
        return added.returncode, (added.stdout + added.stderr).strip()
    args = []
    if author:
        args += ['-c', f'user.name={author}']
    args += ['commit', '--only', '-m', message]
    attribution = 'Co-Authored-By: Claude Code <noreply@anthropic.com>'
    if attribution not in message.splitlines():
        args += ['--trailer', attribution]
    args += ['--', *paths]
    r = git(cwd, *args)
    if r.returncode != 0 and newly_staged:
        if git(cwd, 'rev-parse', '--verify', '-q', 'HEAD').returncode == 0:
            git(cwd, 'reset', '-q', 'HEAD', '--', *newly_staged)
        else:
            git(cwd, 'rm', '--cached', '-q', '--ignore-unmatch', '--', *newly_staged)
    return r.returncode, (r.stdout + r.stderr).strip()


# ── File-state timestamps (change detection) ─────────────────

def snapshot_mtimes(cwd: Path | str, rel_dir: str) -> dict[str, float]:
    """Return ``{repo-relpath: mtime}`` for every file under *cwd*/*rel_dir*."""
    root = Path(cwd) / rel_dir
    if not root.is_dir():
        return {}
    return {str(p.relative_to(Path(cwd))): p.stat().st_mtime
            for p in root.rglob('*') if p.is_file()}


def newest_mtime(base: Path | str, pattern: str, recursive: bool = False) -> float:
    """Max mtime among files matching *pattern* under *base* (0.0 if none)."""
    it = Path(base).rglob(pattern) if recursive else Path(base).glob(pattern)
    return max((p.stat().st_mtime for p in it if p.is_file()), default=0.0)


def oldest_mtime(base: Path | str, pattern: str, recursive: bool = False) -> float:
    """Min mtime among files matching *pattern* under *base* (0.0 if none)."""
    it = Path(base).rglob(pattern) if recursive else Path(base).glob(pattern)
    return min((p.stat().st_mtime for p in it if p.is_file()), default=0.0)
