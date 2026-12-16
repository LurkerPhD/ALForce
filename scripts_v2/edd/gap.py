"""Gap test path classification (format ladder) and cleanup.

Four formats, verified/committed separately (same rules as v1):

    format        location                        verification
    -----------   -----------------------------   ----------------
    unit          tests/unit/test_gap_<cause>.py  pytest must FAIL
    codegen_check  tests/codegen_check/<name>.f     test.py FAIL (no Fortran exe)
    e2e_single    tests/e2e_single/<name>.f       test.py FAIL + Fortran binary
    e2e_multi     tests/e2e_multi/<name>/…        test.py FAIL + Fortran binary
                                                  + CMakeLists/f2c_convert.txt

The gap prefix is fixed at ``gap_`` (``test_gap_`` for unit tests); the
part after the prefix is chosen by the extracting agent from the
reproduced error cause, never the stem.
"""


import json
import shutil
from collections.abc import Iterable
from pathlib import Path

from .config import PROJECT_ROOT
from alcorpora.verify import log
from alcorpora.verify.log import Action


GAP_EXTS = {'.f', '.f90', '.F', '.F90', '.for', '.f77'}
GAP_COMPANION_EXTS = {'.inc', '.h', '.fh', '.fi'}


def is_gap_test_path(rel: str, gap_prefix: str) -> bool:
    """True if a tests/-relative path belongs to a gap test for *gap_prefix*."""
    p = Path(rel)
    if p.parent.name.startswith(gap_prefix):
        return True  # multi-file dir: tests/e2e_multi/gap_ais/CMakeLists.txt ...
    if not p.suffix and p.name.startswith(gap_prefix) \
            and (PROJECT_ROOT / rel).is_dir():
        return True  # bare directory entry for a multi-file test
    if p.suffix.lower() in GAP_EXTS:
        return p.stem.startswith(gap_prefix)
    if p.suffix.lower() in GAP_COMPANION_EXTS \
            and p.stem.startswith(gap_prefix) \
            and len(p.parts) >= 2 \
            and p.parts[1] in ('e2e_single', 'codegen_check'):
        return True
    if p.suffix.lower() == '.py':
        stem = p.stem[5:] if p.stem.startswith('test_') else p.stem
        return stem.startswith(gap_prefix)
    return False


def classify_gap_test_path(rel: str, gap_prefix: str):
    """Classify a changed tests/-relative path.

    Returns ``(format, test_name, commit_path)`` or ``(None, None, None)``.
    """
    p = Path(rel)
    parts = p.parts
    if not parts or parts[0] != 'tests':
        return (None, None, None)

    # unit test: tests/unit/test_gap_<stem>*.py
    if len(parts) >= 2 and parts[1] == 'unit' and p.suffix == '.py':
        stem = p.stem
        gap_name = stem[5:] if stem.startswith('test_') else stem
        if gap_name.startswith(gap_prefix):
            return ('unit', stem, rel)
        return (None, None, None)

    # multi-file: tests/e2e_multi/<name>/... (file or bare dir)
    if len(parts) >= 2 and parts[1] == 'e2e_multi':
        if len(parts) >= 3 and parts[2].startswith(gap_prefix):
            return ('e2e_multi', parts[2], f"tests/e2e_multi/{parts[2]}/")
        return (None, None, None)

    # single-file .f: codegen_check vs e2e_single
    if p.suffix.lower() in GAP_EXTS and p.stem.startswith(gap_prefix):
        if len(parts) >= 2 and parts[1] == 'codegen_check':
            return ('codegen_check', p.stem, rel)
        if len(parts) >= 2 and parts[1] == 'e2e_single':
            return ('e2e_single', p.stem, rel)
        return ('e2e_single', p.stem, rel)  # legacy single-file anywhere
    return (None, None, None)


def collect_gap_commit_paths(
    et_tests: dict[str, dict[str, str]],
    untracked_test_paths: Iterable[str],
    gap_prefix: str = 'gap_',
) -> list[str]:
    """Return all tests/ paths to commit for *et_tests*, including companion headers."""
    paths = {cp for m in et_tests.values() for cp in m.values()}
    single_dirs = {
        Path(cp).parent
        for fmt, m in et_tests.items()
        if fmt in ('e2e_single', 'codegen_check')
        for cp in m.values()
    }
    for rel in untracked_test_paths:
        p = Path(rel)
        if p.parent in single_dirs \
                and p.suffix.lower() in GAP_COMPANION_EXTS \
                and p.stem.startswith(gap_prefix):
            paths.add(rel)
    return sorted(paths)


def find_unaccounted_test_paths(
    et_tests: dict[str, dict[str, str]],
    untracked_test_paths: Iterable[str],
    gap_prefix: str = 'gap_',
) -> list[str]:
    """Return untracked tests/ paths that would not be committed by *et_tests*."""
    covered = set(collect_gap_commit_paths(et_tests, untracked_test_paths, gap_prefix))
    multi_dirs = {cp.rstrip('/') for cp in et_tests.get('e2e_multi', {}).values()}
    multi_prefixes = tuple(f'{d}/' for d in multi_dirs)
    unaccounted: list[str] = []
    for rel in untracked_test_paths:
        if rel in covered or rel.rstrip('/') in multi_dirs or rel.startswith(multi_prefixes):
            continue
        unaccounted.append(rel)
    return sorted(unaccounted)


def cleanup_invalid_tests(new_tests: set[str]) -> None:
    """Remove invalid test files/dirs created by a failed gap extraction."""
    tests_dir = PROJECT_ROOT / 'tests'
    for rel in sorted(new_tests, reverse=True):
        if rel.startswith('tests/'):
            rel = rel[len('tests/'):]
        p = tests_dir / rel
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
                log.raw(f"    cleaned: {rel}/")
            elif p.exists():
                p.unlink(missing_ok=True)
                log.raw(f"    cleaned: {rel}")
        except OSError as e:
            log.action(f"Could not remove {rel}: {e}", action=Action.WARN)


def archive_et_reports(root: Path, entry_id: str) -> list[str]:
    """Move this entry's error-to-test reports out of tdd_log/.

    The error-to-test agent writes its own report (conclusion
    ``created|not_created``, files under tests/) — historically into
    ``tdd_log/<test>_report.json``, the exact filename the tdd phase
    looks up with the *tdd* contract (conclusion ``fixed|not_fixed|
    need_help``, files under src/).  Because report_path() prefers the
    exact name over timestamp-prefixed variants, the error-to-test
    report permanently shadows the tdd contract lookup and every tdd
    attempt fails with "conclusion must be one of ... got 'created'".
    The two report namespaces must stay apart: archive any report for
    this entry whose conclusion marks it as an error-to-test report, so
    the tdd phase starts with a clean lookup.

    Returns the list of archived paths (relative to *root*).
    """
    rdir = root / 'tdd_log'
    if not rdir.is_dir():
        return []
    archive = rdir / 'et_archive'
    candidates = [rdir / f'{entry_id}_report.json']
    candidates += sorted(rdir.glob(f'*_{entry_id}_report.json'))
    archived = []
    for p in dict.fromkeys(candidates):
        try:
            rep = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, json.JSONDecodeError):
            continue
        if rep.get('conclusion') not in ('created', 'not_created'):
            continue  # tdd-phase report (fixed/not_fixed/need_help) — leave it
        archive.mkdir(parents=True, exist_ok=True)
        dest = archive / p.name
        p.replace(dest)
        rel = f"tdd_log/et_archive/{p.name}"
        archived.append(rel)
        log.raw(f"    archived error-to-test report: {rel}")
    return archived
