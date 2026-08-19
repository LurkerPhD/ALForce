"""Git guard: categorize changes, enforce clean critical paths, rollback,
commit.  Uses the low-level helpers from scripts/util/git_utils.py (unchanged).
"""


from pathlib import Path


from git_utils import (  # noqa: F401  (re-exported for callers)
    git_config_user_name, git_status, git_dirty, git_checkout,
    git_commit, snapshot_mtimes,
)

from . import log
from .log import Action


CRITICAL_PATHS = ['src/', 'tests/', 'benchmarks/NASTRAN-95/', 'build_nastran']

# Rollback roots per protected area (passed to git_checkout).
ROLLBACK_DIRS = {'tests': 'tests', 'src': 'src',
                 'nastran': 'benchmarks/NASTRAN-95/source'}


def categorize_paths(paths: list[str]) -> dict:
    """Split file paths into pre-defined directory categories.

    Returns ``src: {runtime, non_runtime, all}``, ``tests: {by_stem, all}``,
    ``nastran``, ``build_nastran``, ``other``.
    """
    src_runtime, src_other = [], []
    tests_by_stem: dict[str, list[str]] = {}
    tests_all, nastran, build_nastran, other = [], [], [], []
    for p in paths:
        if p.startswith('src/runtime/'):
            src_runtime.append(p)
        elif p.startswith('src/'):
            src_other.append(p)
        elif p.startswith('tests/'):
            tests_all.append(p)
            rel = p[len('tests/'):]
            stem = rel.split('/')[0]
            stem = stem.rsplit('.', 1)[0] if '.' in stem else stem
            tests_by_stem.setdefault(stem, []).append(p)
        elif p.startswith('benchmarks/NASTRAN-95/'):
            nastran.append(p)
        elif p.startswith('build_nastran'):
            build_nastran.append(p)
        else:
            other.append(p)
    return {
        'src': {'runtime': src_runtime, 'non_runtime': src_other,
                'all': src_runtime + src_other},
        'tests': {'by_stem': tests_by_stem, 'all': tests_all},
        'nastran': nastran,
        'build_nastran': build_nastran,
        'other': other,
    }


def git_status_all(root: Path) -> dict:
    """Single ``git status --porcelain`` call with categorized views.

    Top-level keys: ``modified / untracked / deleted / staged / all``.
    ``by_type`` → each key pre-categorized via :func:`categorize_paths`.
    """
    gs = git_status(root)
    gs['by_type'] = {
        'modified': categorize_paths(gs['modified']),
        'untracked': categorize_paths(gs['untracked']),
        'deleted': categorize_paths(gs['deleted']),
        'staged': categorize_paths(gs['staged']),
    }
    return gs


def check_critical_clean(root: Path) -> list[str]:
    """Return the dirty critical paths (src/, tests/, NASTRAN, build_nastran).

    Non-critical dirt (scripts/, docs/, *.md, *.json) is allowed.
    """
    return git_dirty(root, CRITICAL_PATHS)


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
