"""Agent output contract: validation of ``tdd_log/<id>_report.json``.

Determinism comes from the contract: the agent must produce a report with
exactly these fields, and the script refuses to proceed when the contract
is violated (missing report, wrong id, out-of-scope files, ...).
"""


import json
from pathlib import Path

SCHEMA_VERSION = 1
CONCLUSIONS = ('fixed', 'not_fixed', 'need_help')
REPORT_DIR = 'tdd_log'  # relative to PROJECT_ROOT


def report_candidates(root: Path, entry_id: str) -> list[Path]:
    """All report file paths that could belong to *entry_id*.

    The exact name plus timestamp-prefixed variants (``tdd_<ts>_<id>
    _report.json``) plus the stripped ``test_`` variant.  De-duplicated,
    preferred order first.
    """
    rdir = root / REPORT_DIR
    cands = [rdir / f'{entry_id}_report.json']
    cands += sorted(rdir.glob(f'tdd_*_{entry_id}_report.json'),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    if entry_id.startswith('test_'):
        stripped = entry_id[len('test_'):]
        cands.append(rdir / f'{stripped}_report.json')
        cands += sorted(rdir.glob(f'tdd_*_{stripped}_report.json'),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    return list(dict.fromkeys(cands))


def report_path(root: Path, entry_id: str) -> Path:
    """Locate the entry's report file.

    No filename protocol: the exact ``<entry_id>_report.json`` is preferred,
    but agent-written reports with a timestamp prefix (e.g.
    ``tdd_<ts>_<entry_id>_report.json``) are accepted too — the newest
    match wins, so a retried agent run supersedes earlier attempts.  If
    nothing matches, the exact path is returned and ``load_report`` reports
    it as missing.
    """
    exact = root / REPORT_DIR / f'{entry_id}_report.json'
    for p in report_candidates(root, entry_id):
        if p.exists():
            return p
    return exact


def remove_report(root: Path, entry_id: str) -> list[Path]:
    """Delete this entry's report file(s) — 用后即删.

    The contract JSON is a transient handoff artifact consumed by the flow
    (``check_report_contract`` / ``commit_src``); the durable record of the
    work is the agent's full-output log.  Returns the removed paths.
    """
    removed = []
    for p in report_candidates(root, entry_id):
        try:
            p.unlink()
            removed.append(p)
        except FileNotFoundError:
            pass
    return removed


def load_report(path: Path) -> tuple[dict | None, list[str]]:
    """Load and parse the report file. Returns (report, errors)."""
    if not path.exists():
        return None, [f"report file missing: {path}"]
    try:
        report = json.loads(path.read_text(encoding='utf-8'))
    except (json.JSONDecodeError, OSError) as e:
        return None, [f"report is not valid JSON: {e}"]
    if not isinstance(report, dict):
        return None, ["report must be a JSON object"]
    return report, []


def validate_report(report: dict, entry_id: str,
                    root: Path | None = None) -> list[str]:
    """Validate the report against the contract. Returns error list (empty = ok).

    ``files_changed`` is strictly src/-only (``need_help`` is descriptive).
    The normal TDD fixer never touches ``tests/``: a new test file is no
    longer accepted here and no flow step commits one.  *root* is kept in
    the signature for callers that still pass it, but the untracked-gap-
    variant allowance it used to enable has been removed.
    """
    errors: list[str] = []

    if report.get('schema_version') != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}, "
                      f"got {report.get('schema_version')!r}")
    rid = report.get('id')
    id_ok = rid == entry_id or (
        isinstance(rid, str) and rid.endswith('_' + entry_id))
    if not id_ok and isinstance(entry_id, str) \
            and entry_id.startswith('test_') \
            and rid == entry_id[len('test_'):]:
        # Unit tests carry a test_ prefix in their entry id; an agent may
        # omit it when stamping the report id (test_gap_foo → gap_foo).
        id_ok = True
    if not id_ok:
        errors.append(f"report id {rid!r} does not match entry '{entry_id}'")

    conclusion = report.get('conclusion')
    if conclusion not in CONCLUSIONS:
        errors.append(f"conclusion must be one of {CONCLUSIONS}, got {conclusion!r}")

    files = report.get('files_changed')
    # need_help declares the committed test case itself broken — outside
    # the reach of any src/ fix — so there is no src/ change to declare;
    # its files_changed is descriptive (may be empty or name the broken
    # test infra).  Enforcing the src/ scope here would reject the report
    # and blind-retry a case that can never be fixed by src/ (observed:
    # the test_lexer need_help report was rejected on its tests/ path and
    # the entry looped forever instead of being parked for review).
    is_need_help = report.get('conclusion') == 'need_help'
    if not isinstance(files, list) or not files:
        if not is_need_help:
            errors.append("files_changed must be a non-empty list")
    else:
        has_src = any(isinstance(f, str) and f.startswith('src/')
                      for f in files)
        for f in files:
            if not isinstance(f, str) or not f.startswith('src/'):
                if is_need_help:
                    continue  # descriptive only
                errors.append(
                    f"files_changed entry out of scope "
                    f"(must be under src/): {f!r}")
        if not is_need_help and not has_src:
            errors.append("files_changed must contain at least one "
                          "src/ entry when conclusion is not need_help")

    verification = report.get('verification')
    if not isinstance(verification, list) or not verification:
        errors.append("verification must be a non-empty list of {command, result, note}")
    else:
        for v in verification:
            if not isinstance(v, dict) or 'command' not in v:
                errors.append(f"verification item missing 'command': {v!r}")
                continue
            if v.get('result') not in ('pass', 'fail'):
                errors.append(f"verification item result must be pass|fail: {v!r}")

    if not report.get('root_cause'):
        errors.append("root_cause is required")
    return errors


def validate_report_file(path: Path, entry_id: str,
                         root: Path | None = None
                         ) -> tuple[dict | None, list[str]]:
    """Convenience: load + validate. Returns (report, errors)."""
    report, errs = load_report(path)
    if report is None:
        return None, errs
    return report, validate_report(report, entry_id, root=root)
