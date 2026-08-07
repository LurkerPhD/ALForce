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
    if exact.exists():
        return exact
    prefixed = sorted(
        (root / REPORT_DIR).glob(f'*_{entry_id}_report.json'),
        key=lambda p: p.stat().st_mtime, reverse=True)
    return prefixed[0] if prefixed else exact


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


def validate_report(report: dict, entry_id: str) -> list[str]:
    """Validate the report against the contract. Returns error list (empty = ok)."""
    errors: list[str] = []

    if report.get('schema_version') != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}, "
                      f"got {report.get('schema_version')!r}")
    if report.get('id') != entry_id and not (
            isinstance(report.get('id'), str)
            and report['id'].endswith('_' + entry_id)):
        errors.append(f"report id {report.get('id')!r} does not match entry '{entry_id}'")

    conclusion = report.get('conclusion')
    if conclusion not in CONCLUSIONS:
        errors.append(f"conclusion must be one of {CONCLUSIONS}, got {conclusion!r}")

    files = report.get('files_changed')
    if not isinstance(files, list) or not files:
        errors.append("files_changed must be a non-empty list")
    else:
        for f in files:
            if not isinstance(f, str) or not f.startswith('src/'):
                errors.append(f"files_changed entry out of scope (must be under src/): {f!r}")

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


def validate_report_file(path: Path, entry_id: str) -> tuple[dict | None, list[str]]:
    """Convenience: load + validate. Returns (report, errors)."""
    report, errs = load_report(path)
    if report is None:
        return None, errs
    return report, validate_report(report, entry_id)
