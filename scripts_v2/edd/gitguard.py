"""Git guard: categorize changes, enforce clean critical paths, rollback,
commit.  Uses the low-level helpers from scripts/util/git_utils.py (unchanged).
"""


import shutil
from pathlib import Path


from git_utils import (  # noqa: F401  (re-exported for callers)
    git_config_user_name, git_status, git_dirty, git_checkout,
    git_commit, snapshot_mtimes,
)

from alcorpora.verify import log
from alcorpora.verify.log import Action


CRITICAL_PATHS = ['src/', 'tests/']

#: The two roots of the ACTIVE corpus a guard protects, repo-relative, or
#: ``('', '')`` for a checkout that names none.  Read from the corpus config
#: rather than hardcoded: which directories are "the corpus's own source" and
#: "its build tree" is a per-corpus fact (NASTRAN's is not MYSTRAN's), and
#: hardcoding one corpus left every other corpus's tree unprotected.
def corpus_guard_paths(cfg: dict | None, repo_root: Path) -> tuple[str, str]:
    """``(source_prefix, build_prefix)`` for *cfg*, repo-relative.

    *source_prefix* protects the corpus's own source tree (a check-out the
    agent must never edit); *build_prefix* protects its build tree.  A
    relative ``target_dir``/``corpus_root`` is taken against the repo root.
    """
    if not cfg:
        return '', ''

    def _rel(value) -> str:
        if not value:
            return ''
        p = Path(value)
        if p.is_absolute():
            try:
                return str(p.relative_to(repo_root)).rstrip('/') + '/'
            except ValueError:
                return ''
        return str(p).rstrip('/') + '/'

    return _rel(cfg.get('corpus_root')), _rel(cfg.get('target_dir'))


def categorize_paths(paths: list[str], *,
                     source_prefix: str = '', build_prefix: str = '') -> dict:
    """Split file paths into pre-defined directory categories.

    Returns ``src: {runtime, non_runtime, all}``, ``tests: {by_stem, all}``,
    ``corpus`` (the ACTIVE corpus's own source tree and build tree, per
    *source_prefix*/*build_prefix*), ``other``.
    """
    src_runtime, src_other = [], []
    tests_by_stem: dict[str, list[str]] = {}
    tests_all, corpus, other = [], [], []
    for p in paths:
        if p.startswith('src/alforce/runtime/'):
            src_runtime.append(p)
        elif p.startswith('src/'):
            src_other.append(p)
        elif p.startswith('tests/'):
            tests_all.append(p)
            rel = p[len('tests/'):]
            stem = rel.split('/')[0]
            stem = stem.rsplit('.', 1)[0] if '.' in stem else stem
            tests_by_stem.setdefault(stem, []).append(p)
        elif (source_prefix and p.startswith(source_prefix)) or \
                (build_prefix and p.startswith(build_prefix)):
            corpus.append(p)
        else:
            other.append(p)
    return {
        'src': {'runtime': src_runtime, 'non_runtime': src_other,
                'all': src_runtime + src_other},
        'tests': {'by_stem': tests_by_stem, 'all': tests_all},
        'corpus': corpus,
        'other': other,
    }


def git_status_all(root: Path, *, source_prefix: str = '',
                   build_prefix: str = '') -> dict:
    """Single ``git status --porcelain`` call with categorized views.

    Top-level keys: ``modified / untracked / deleted / staged / all``.
    ``by_type`` → each key pre-categorized via :func:`categorize_paths`.
    """
    gs = git_status(root, ['.', ':!.pi'])
    gs['by_type'] = {
        'modified': categorize_paths(gs['modified'], source_prefix=source_prefix,
                                     build_prefix=build_prefix),
        'untracked': categorize_paths(gs['untracked'], source_prefix=source_prefix,
                                      build_prefix=build_prefix),
        'deleted': categorize_paths(gs['deleted'], source_prefix=source_prefix,
                                    build_prefix=build_prefix),
        'staged': categorize_paths(gs['staged'], source_prefix=source_prefix,
                                   build_prefix=build_prefix),
    }
    return gs


def check_critical_clean(root: Path, *,
                         source_prefix: str = '',
                         build_prefix: str = '') -> list[str]:
    """Return the dirty critical paths (src/, tests/, and the corpus's own).

    Non-critical dirt (scripts/, docs/, *.md, *.json) is allowed.  The
    corpus's source and build trees are critical only when a caller names
    them (from the active corpus's config); without them the guard covers
    the transpiler's own src/ and tests/.
    """
    critical = list(CRITICAL_PATHS)
    if source_prefix:
        critical.append(source_prefix)
    if build_prefix:
        critical.append(build_prefix)
    return git_dirty(root, critical)


def remove_untracked(root: Path, rel_paths, under: str) -> list[str]:
    """Delete the UNTRACKED *rel_paths* that live under *root*/*under*.

    ``verify(..., rollback_dir='src')`` is ``git checkout -- src/``, which
    restores tracked files and leaves every untracked one where the agent put
    it.  A rejected attempt therefore kept its stray files (a symlinked
    package, copied headers), and the NEXT attempt failed on that debris
    instead of on its own work.  The caller passes git's own untracked list,
    so a tracked file can never be named here; a path that is not inside
    *under* is refused outright.  Returns the removed paths.
    """
    base = (root / under).resolve()
    removed: list[str] = []
    for rel in sorted(set(rel_paths), reverse=True):
        p = root / rel.rstrip('/')
        # resolve the PARENT only: the entry itself may be a symlink, and
        # following it would test (and delete) its target's location.
        try:
            p.parent.resolve().relative_to(base)
        except ValueError:
            log.action(f'Not removing {rel}: outside {under}/', action=Action.WARN)
            continue
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.is_symlink() or p.exists():
                p.unlink()
            else:
                continue
        except OSError as exc:
            log.action(f'Could not remove {rel}: {exc}', action=Action.WARN)
            continue
        removed.append(rel)
        log.raw(f'    cleaned: {rel}')
    return removed


def verify(condition: bool, fail_msg: str, root: Path,
           rollback_dir: str = '', ok_msg: str | None = None) -> bool:
    """Check a guard condition; on failure print + optionally rollback.

    *ok_msg* is printed on success.  When omitted it falls back to
    *fail_msg*, so existing callers that only pass a failure description
    keep their (possibly negative-phrased) message.
    """
    if not condition:
        log.action(f"{fail_msg}", action=Action.FAIL)
        if rollback_dir:
            log.action(f"git checkout -- {rollback_dir}/ ...",
                       action=Action.WARN)
            git_checkout(root, [rollback_dir + '/'])
        return False
    log.action(f"{ok_msg or fail_msg}", action=Action.OK)
    return True
