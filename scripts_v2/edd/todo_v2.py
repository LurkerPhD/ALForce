"""todo_v2.yml: the full test-status table, pure YAML.

Every test has one entry; ``update`` only moves entries between
open/done/skip; human-managed entries (kind=requirement, ...) are never
touched.  The machine truth is the whole file — no prose sections.

Layout::

    updated: 2026-08-06 14:47:24
    generator: scripts_v2/test.py update
    entries:
      - id: gap_fndpnt
        status: open
        kind: e2e_single
        test: gap_fndpnt
        fail_type: BUILD_FAIL
        configs: [i4_gfortran]
        created: '2026-08-06 10:57:24'
      - id: req_manual_audit      # human-managed, untouched by update
        status: open
        kind: requirement
        body: |
          - [ ] 人工审计 COMMON 布局

Format errors are fatal (never silently ignored), so a corrupted file
stops the loop instead of derailing it.
"""



import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REQUIRED_FIELDS = ('id', 'status', 'kind')
VALID_STATUS = ('open', 'done', 'skip')
# Four test kinds (kind-dispatched verification in tdd/verify) plus
# human-managed requirements; legacy test_case/unit_test still parse.
VALID_KIND = ('e2e_single', 'e2e_multi', 'custom', 'convert_only', 'unit',
              'requirement', 'test_case', 'unit_test')

_HEADER_RE = re.compile(r'^###\s+(.+?)\s*$')
_FENCE = '```yaml'
_FENCE_CLOSE = '```'


class TodoFormatError(Exception):
    """Raised on any structural problem in the todo file (fatal)."""


@dataclass
class Entry:
    id: str
    status: str = 'open'
    kind: str = 'test_case'
    stem: str = ''
    test: str = ''
    fail_type: str = 'OTHER'
    configs: list[str] = field(default_factory=list)
    log_path: str = ''
    created: str = ''
    retries: int = 0
    body: str = ''  # human-readable prose, not parsed


def _to_dict(e: Entry) -> dict:
    """Serialize an entry, omitting default/empty fields (compact file)."""
    d = {'id': e.id, 'status': e.status, 'kind': e.kind}
    if e.stem:
        d['stem'] = e.stem
    if e.test:
        d['test'] = e.test
    if e.fail_type and e.fail_type != 'OTHER':
        d['fail_type'] = e.fail_type
    if e.configs:
        d['configs'] = e.configs
    if e.log_path:
        d['log_path'] = e.log_path
    if e.created:
        d['created'] = e.created
    if e.retries:
        d['retries'] = e.retries
    if e.body:
        d['body'] = e.body
    return d


def _from_dict(d: dict) -> Entry:
    return Entry(
        id=d['id'],
        status=d.get('status', 'open'),
        kind=d.get('kind', 'test_case'),
        stem=d.get('stem', ''),
        test=d.get('test', ''),
        fail_type=d.get('fail_type', 'OTHER'),
        configs=list(d.get('configs', [])),
        log_path=d.get('log_path', ''),
        created=d.get('created', ''),
        retries=d.get('retries', 0),
        body=d.get('body', ''),
    )


def parse(path: Path) -> list[Entry]:
    """Parse the pure-YAML table.  Any structural problem is fatal.

    Accepts three layouts:
      - sectioned list (``- open: [...]`` — editor-collapsible, current);
      - sectioned dict (``open: [...]`` / ``done:`` / ``skip:``);
      - legacy single ``entries:`` list.
    """
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except yaml.YAMLError as e:
        raise TodoFormatError(f"{path.name} yaml parse error: {e}")
    if isinstance(data, list):
        # - open: [...]  - done: [...]  - skip: [...]
        raw_all: list = []
        for i, item in enumerate(data):
            if not isinstance(item, dict) or len(item) != 1:
                raise TodoFormatError(
                    f"{path.name}: section #{i} must be a single-key mapping")
            section, section_raw = next(iter(item.items()))
            if not isinstance(section_raw, list):
                raise TodoFormatError(
                    f"{path.name}: '{section}' must be a list")
            raw_all += section_raw
        entries_raw: list = raw_all
    elif isinstance(data, dict):
        if 'entries' in data:
            entries_raw = data['entries']
        else:
            sections = [(k, data.get(k)) for k in ('open', 'done', 'skip')]
            if not any(v for _, v in sections):
                raise TodoFormatError(f"{path.name}: missing 'entries' or "
                                      f"'open'/'done'/'skip' lists")
            entries_raw = []
            for section, section_raw in sections:
                if section_raw is None:
                    continue
                if not isinstance(section_raw, list):
                    raise TodoFormatError(
                        f"{path.name}: '{section}' must be a list")
                entries_raw += section_raw
    else:
        raise TodoFormatError(f"{path.name}: top level must be a list "
                              f"or a mapping")
    seen: set[str] = set()
    entries: list[Entry] = []
    for i, raw in enumerate(entries_raw):
        if not isinstance(raw, dict):
            raise TodoFormatError(
                f"{path.name}: entry #{i} must be a mapping")
        for f in REQUIRED_FIELDS:
            if f not in raw:
                raise TodoFormatError(
                    f"{path.name}: entry #{i} missing required field '{f}'")
        if raw['status'] not in VALID_STATUS:
            raise TodoFormatError(
                f"{path.name}: entry '{raw['id']}' bad status: "
                f"{raw['status']}")
        if raw['kind'] not in VALID_KIND:
            raise TodoFormatError(
                f"{path.name}: entry '{raw['id']}' bad kind: "
                f"{raw['kind']}")
        if raw['id'] in seen:
            raise TodoFormatError(
                f"{path.name}: duplicate entry id: {raw['id']}")
        seen.add(raw['id'])
        entries.append(_from_dict(raw))
    return entries


def write(path: Path, entries: list[Entry]) -> None:
    """Serialize the table as three editor-collapsible list sections.

    Top level is a LIST of single-key mappings (``- open: [...]``, etc.)
    because editors only show fold arrows on list items — a plain
    ``open:`` mapping key does not fold.  Metadata lives in header
    comments; the stats line shows the state at a glance.
    """
    rank = {'open': 0, 'done': 1, 'skip': 2}
    ordered = sorted(entries, key=lambda e: (rank.get(e.status, 9), e.id))
    sections: list[dict] = []
    for status in ('open', 'done', 'skip'):
        items = [e for e in ordered if e.status == status]
        if items:
            sections.append({status: [_to_dict(e) for e in items]})
    n_open = sum(len(s.get('open', [])) for s in sections if 'open' in s)
    n_done = sum(len(s.get('done', [])) for s in sections if 'done' in s)
    n_skip = sum(len(s.get('skip', [])) for s in sections if 'skip' in s)
    header = (f"# DeepF2C 待办列表 (v2) — open: {n_open}  "
              f"done: {n_done}  skip: {n_skip}\n"
              f"# updated: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
              f"# generator: scripts_v2/test.py update\n")
    path.write_text(header + yaml.safe_dump(sections, allow_unicode=True,
                                            sort_keys=False,
                                            default_flow_style=False),
                    encoding='utf-8')


def _parse_markdown(path: Path) -> list[Entry]:
    """Legacy parser for the old todo_v2.md layout — used only by
    :func:`migrate_legacy`."""
    if not path.exists():
        return []
    lines = path.read_text(encoding='utf-8').splitlines()
    n = len(lines)
    entries: list[Entry] = []
    entry_id = None
    yaml_lines: list[str] = []
    body_lines: list[str] = []
    k = 0
    while k < n:
        line = lines[k]
        m = _HEADER_RE.match(line.rstrip())
        if m:
            if entry_id is not None:
                entries.append(_finish_legacy_entry(
                    entry_id, yaml_lines, body_lines))
            entry_id = m.group(1)
            yaml_lines, body_lines = [], []
        elif entry_id is not None and line.strip() == _FENCE:
            k += 1
            while k < n and lines[k].strip() != _FENCE_CLOSE:
                yaml_lines.append(lines[k])
                k += 1
            if k >= n:
                raise TodoFormatError(
                    f"entry '{entry_id}' yaml block is not closed")
        elif entry_id is not None and not line.strip().startswith(('###', '##')):
            body_lines.append(line)
        k += 1
    if entry_id is not None:
        entries.append(_finish_legacy_entry(entry_id, yaml_lines, body_lines))
    return entries


def _finish_legacy_entry(entry_id: str, yaml_lines: list[str],
                         body_lines: list[str]) -> Entry:
    try:
        meta = yaml.safe_load('\n'.join(yaml_lines)) or {}
    except yaml.YAMLError as e:
        raise TodoFormatError(f"entry '{entry_id}' yaml parse error: {e}")
    if not isinstance(meta, dict):
        raise TodoFormatError(f"entry '{entry_id}' yaml block must be a mapping")
    for f in REQUIRED_FIELDS:
        if f not in meta:
            raise TodoFormatError(
                f"entry '{entry_id}' missing required field '{f}'")
    if meta['status'] not in VALID_STATUS:
        raise TodoFormatError(f"entry '{entry_id}' bad status: {meta['status']}")
    if meta['kind'] not in VALID_KIND:
        raise TodoFormatError(f"entry '{entry_id}' bad kind: {meta['kind']}")
    e = Entry(
        id=meta['id'],
        status=meta['status'],
        kind=meta['kind'],
        stem=meta.get('stem', ''),
        test=meta.get('test', ''),
        fail_type=meta.get('fail_type', 'OTHER'),
        configs=list(meta.get('configs', [])),
        log_path=meta.get('log_path', ''),
        created=meta.get('created', ''),
        retries=meta.get('retries', 0),
        body=meta.get('body', ''),
    )
    if body_lines and not e.body:
        e.body = '\n'.join(body_lines).strip('\n')
    return e


def migrate_legacy(md_path: Path, yml_path: Path) -> bool:
    """One-time migration of the old todo_v2.md layout to pure YAML."""
    if yml_path.exists() or not md_path.exists():
        return False
    entries = _parse_markdown(md_path)
    write(yml_path, entries)
    md_path.unlink()
    return True


def next_open(entries: list[Entry]) -> Entry | None:
    for e in entries:
        if e.status == 'open':
            return e
    return None


def _update(path: Path, entry_id: str, fn) -> None:
    entries = parse(path)
    for e in entries:
        if e.id == entry_id:
            fn(e)
            break
    else:
        raise TodoFormatError(f"entry not found: {entry_id}")
    write(path, entries)


def mark_done(path: Path, entry_id: str) -> None:
    _update(path, entry_id, lambda e: setattr(e, 'status', 'done'))


def mark_skip(path: Path, entry_id: str) -> None:
    _update(path, entry_id, lambda e: setattr(e, 'status', 'skip'))


def mark_reopen(path: Path, entry_id: str) -> None:
    """Reopen a skipped entry (human decision) back to open."""
    _update(path, entry_id, lambda e: setattr(e, 'status', 'open'))


def bump_retries(path: Path, entry_id: str) -> None:
    _update(path, entry_id, lambda e: setattr(e, 'retries', e.retries + 1))


def add_entry(path: Path, entry: Entry) -> bool:
    """Append *entry* if its id is not already present. Returns True if added."""
    entries = parse(path)
    if any(e.id == entry.id for e in entries):
        return False
    entries.append(entry)
    write(path, entries)
    return True


# ── Generation from run results ───────────────────────────────
def generate(failures: dict[str, dict], unit_failures: list[str],
             existing: list[Entry] | None = None) -> list[Entry]:
    """Build the entry list from run results.

    *failures*: ``{test_name: {"configs": [...], "fail_type": str}}``.
    Existing entries keep their status (done entries stay done; open entries
    are refreshed with current failure data).  Requirement entries are
    preserved untouched (human-managed).
    """
    existing = existing or []
    by_id = {e.id: e for e in existing}
    now = time.strftime('%Y-%m-%d %H:%M:%S')

    result: list[Entry] = []
    for test, info in sorted(failures.items()):
        old = by_id.get(test)
        result.append(Entry(
            id=test,
            status=old.status if old and old.status == 'done' else 'open',
            kind=info.get('kind', 'test_case'),
            stem=old.stem if old else '',
            test=test,
            fail_type=info.get('fail_type', 'OTHER'),
            configs=sorted(info.get('configs', [])),
            log_path=old.log_path if old else '',
            created=old.created if old else now,
            retries=old.retries if old else 0,
            body=old.body if old else '',
        ))
    for uid in sorted(unit_failures):
        old = by_id.get(uid)
        result.append(Entry(
            id=uid,
            status=old.status if old and old.status == 'done' else 'open',
            kind='unit',
            stem=old.stem if old else '',
            test=old.test if old else '',
            fail_type='UNIT',
            configs=[],
            log_path=old.log_path if old else '',
            created=old.created if old else now,
            retries=old.retries if old else 0,
            body=old.body if old else '',
        ))
    # Preserve human-managed entries (requirement / skip) that no longer fail
    for e in existing:
        if e.kind == 'requirement' or e.status == 'skip':
            if e.id not in {x.id for x in result}:
                result.append(e)
    return result


# ── Full status table sync (update) ───────────────────────────
MANAGED_KINDS = {'e2e_single', 'e2e_multi', 'custom', 'convert_only', 'unit'}


def sync_with_results(entries: list[Entry], results: list,
                      known_tests: dict[str, str],
                      blacklist_tests: set[str]) -> list[Entry]:
    """Reconcile the full test-status table with the latest run results.

    todo_v2.md is the status table of ALL tests: every known test has an
    entry and ``update`` only moves entries between open/done/skip.

      - real failure in any config → open; all configs pass → done;
      - blacklisted tests (no real result) → skip;
      - newly discovered tests are appended with their result status;
      - entries whose test no longer exists are removed;
      - human-managed entries (kind outside MANAGED_KINDS, e.g.
        requirement) are never touched.

    *known_tests*: ``{test: kind}`` for every discovered test.
    *results*: RunResult-like objects (``status`` / ``config`` attrs).
    """
    # Per-test outcome from real results (SKIP/NOT_FOUND are not real
    # outcomes — blacklisting decides those).
    by_test: dict[str, list] = {}
    for r in results:
        by_test.setdefault(r.test, []).append(r)
    outcome: dict[str, str] = {}
    for t, rs in by_test.items():
        real = [r for r in rs
                if getattr(r, 'status', '') not in ('SKIP', 'NOT_FOUND')]
        if not real:
            continue
        outcome[t] = 'open' if any(r.status != 'PASS' for r in real) \
            else 'done'

    managed = [e for e in entries if e.kind in MANAGED_KINDS]
    others = [e for e in entries if e.kind not in MANAGED_KINDS]

    new_list: list[Entry] = []
    seen: set[str] = set()
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    for e in managed:
        t = e.test or e.id
        if t in outcome:
            e.status = outcome[t]
            if outcome[t] == 'open':
                fails = [r for r in by_test[t] if r.status != 'PASS']
                if fails:
                    e.fail_type = fails[0].status
                    e.configs = sorted({r.config for r in fails})
        elif t in blacklist_tests:
            e.status = 'skip'
        else:
            continue  # test no longer exists — drop its entry
        seen.add(t)
        new_list.append(e)

    for t, kind in sorted(known_tests.items()):
        if t in seen:
            continue
        new_list.append(Entry(
            id=t,
            status='skip' if t in blacklist_tests else outcome.get(t, 'open'),
            kind=kind, stem='', test=t, fail_type='OTHER', configs=[],
            log_path='', created=now, retries=0, body=''))

    return new_list + others


def apply_incremental_results(entries: list[Entry], results: list,
                              known_tests: dict[str, str],
                              blacklist_tests: set[str]) -> list[Entry]:
    """Merge a partial run's results into the table (per-config progress).

    Unlike :func:`sync_with_results` (full-table rebuild used by
    ``update``), this is called after every single-config / partial
    ``run`` so a pass on one config advances the entry without waiting
    for the full matrix:

      - PASS on ``config`` removes that config from the entry's
        remaining-failure ``configs``; when ``configs`` becomes empty the
        entry moves to ``done`` and ``fail_type`` is cleared.
      - non-PASS on ``config`` re-opens the entry (or keeps it open),
        records the config and the failing status.
      - entries with no result in this run are left untouched (partial
        runs must never clobber other tests' progress).
      - blacklisted tests with no real result become ``skip``; newly
        discovered tests are appended (blacklisted -> skip, else open).
    """
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    managed = [e for e in entries if e.kind in MANAGED_KINDS]
    others = [e for e in entries if e.kind not in MANAGED_KINDS]
    by_id = {e.id: e for e in managed}
    touched: set[str] = set()

    for r in results:
        if getattr(r, 'status', '') in ('SKIP', 'NOT_FOUND'):
            continue
        t = r.test
        e = by_id.get(t)
        if e is None:
            e = Entry(
                id=t, status='open',
                kind=known_tests.get(t, 'test_case'),
                stem='', test=t, fail_type='OTHER', configs=[],
                log_path='', created=now, retries=0, body='')
            by_id[t] = e
        touched.add(t)
        cfg = r.config
        if r.status == 'PASS':
            if cfg in e.configs:
                e.configs.remove(cfg)
            if not e.configs:
                e.status = 'done'
                e.fail_type = 'OTHER'
        else:
            if cfg not in e.configs:
                e.configs.append(cfg)
            e.status = 'open'
            e.fail_type = r.status

    # Blacklisted tests with no real result in this run → skip.
    for e in by_id.values():
        if e.id in blacklist_tests and e.id not in touched:
            e.status = 'skip'

    # Append newly discovered tests not yet in the table.
    existing = set(by_id)
    for t, kind in sorted(known_tests.items()):
        if t in existing:
            continue
        by_id[t] = Entry(
            id=t,
            status='skip' if t in blacklist_tests else 'open',
            kind=kind, stem='', test=t, fail_type='OTHER', configs=[],
            log_path='', created=now, retries=0, body='')

    return list(by_id.values()) + others
