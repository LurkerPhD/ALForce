"""Agent output contract: validation of ``tdd_log/<id>_report.json``.

Determinism comes from the contract: the agent must produce a report with
exactly these fields, and the script refuses to proceed when the contract
is violated (missing report, wrong id, out-of-scope files, ...).
"""


import json
import re
from pathlib import Path

SCHEMA_VERSION = 1
CONCLUSIONS = ('fixed', 'not_fixed', 'need_help')
REPORT_DIR = 'tdd_log'  # relative to PROJECT_ROOT


def report_candidates(root: Path, entry_id: str) -> list[Path]:
    """All report file paths that belong strictly to *entry_id*."""
    rdir = root / REPORT_DIR
    ts_pat = re.compile(rf'^tdd_\d+(?:_\d+)*_{re.escape(entry_id)}_report\.json$')
    cands = [rdir / f'{entry_id}_report.json']
    cands += sorted(
        (p for p in rdir.glob(f'tdd_*_{entry_id}_report.json') if ts_pat.match(p.name)),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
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


def remove_report(root: Path, entry_id: str, *, consumed_path: Path | None = None) -> list[Path]:
    """Delete this entry's consumed report file(s) — 用后即删."""
    targets = [consumed_path] if consumed_path is not None else report_candidates(root, entry_id)
    removed = []
    for p in targets:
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
        isinstance(rid, str)
        and bool(re.match(rf'^tdd_\d+(?:_\d+)*_{re.escape(entry_id)}$', rid))
    )
    if not id_ok:
        errors.append(f"report id {rid!r} does not match entry '{entry_id}'")

    conclusion = report.get('conclusion')
    if conclusion not in CONCLUSIONS:
        errors.append(f"conclusion must be one of {CONCLUSIONS}, got {conclusion!r}")

    files = report.get('files_changed')
    # need_help declares the committed test case itself broken — outside
    # the reach of any src/ fix — so there is no src/ change to declare;
    # its files_changed is descriptive (may be empty or name the broken
    # test infra).  not_fixed may also legitimately leave src/ untouched
    # (files_changed=[]) when the agent proves an irreconcilable blocker
    # without fabricating an ad-hoc hack.  Enforcing non-empty files_changed
    # there would reject a valid not_fixed report as a schema violation and
    # erase its root_cause before the workflow sees it.
    is_need_help = conclusion == 'need_help'
    allows_empty_files = conclusion in ('need_help', 'not_fixed')
    if not isinstance(files, list) or not files:
        if not isinstance(files, list) or not allows_empty_files:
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
