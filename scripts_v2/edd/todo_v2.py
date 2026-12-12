"""todo_v2.yml: the full test-status table, pure YAML.

Every test has one entry; ``test.py run`` only moves entries between
open/done/skip; human-managed entries (kind=requirement, ...) are never
touched.  The machine truth is the whole file — no prose sections.

Layout (three editor-collapsible sections; the section is the status
authority — no per-entry ``status`` field)::

    - open:
      - id: gap_fndpnt
        kind: e2e_single
        test: gap_fndpnt
        fail_type: BUILD_FAIL
        configs: [i4_gfortran]
        created: '2026-08-06 10:57:24'
      - id: req_manual_audit      # human-managed, untouched by update
        kind: requirement
        body: |
          - [ ] 人工审计 COMMON 布局
    - done:
      - id: add_reals
        kind: e2e_single
        created: '2026-08-06 10:57:24'

Format errors are fatal (never silently ignored), so a corrupted file
stops the loop instead of derailing it.
"""



from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

import yaml

from alcorpora.verify import log
from . import runner
from . import store

# Track which todo path was last exported from a given DB so tests writing
# multiple distinct YAML files in one tmp_path never cross-read.
_LAST_TODO_PATH: dict[Path, Path] = {}


class TodoStatus(str, Enum):
    """Entry lifecycle status — the YAML *section* is the authority."""
    OPEN = 'open'
    DONE = 'done'
    SKIP = 'skip'


class FailType(str, Enum):
    """Entry failure-state tag.  Open value space — anything unknown is
    OTHER.  Distinct from StemState: this is a todo entry's failure
    annotation, not a stem lifecycle status."""
    OTHER = 'OTHER'
    BUILD_FAIL = 'BUILD_FAIL'
    DIFF = 'DIFF'
    UNIT = 'UNIT'


REQUIRED_FIELDS = ('id', 'kind')
VALID_STATUS = tuple(s.value for s in TodoStatus)
# Test kinds (kind-dispatched verification in tdd/verify) plus human-managed
# requirements.  The kinds are declared ONCE, in the runner (runner.ALL_KINDS):
# a second copy here silently drifts the moment a kind is added -- the sync
# writes the new kind and the *next* parse rejects the file as "bad kind".
VALID_KIND = tuple(runner.ALL_KINDS) + ('requirement',)


class TodoFormatError(Exception):
    """Raised on any structural problem in the todo file (fatal)."""


@dataclass
class Entry:
    id: str
    status: TodoStatus = TodoStatus.OPEN
    kind: str = 'e2e_single'
    stem: str = ''
    test: str = ''
    fail_type: FailType = FailType.OTHER
    configs: list[str] = field(default_factory=list)
    log_path: str = ''
    created: str = ''
    retries: int = 0
    body: str = ''  # human-readable prose, not parsed


def _to_dict(e: Entry) -> dict:
    """Serialize an entry, omitting default/empty/redundant fields.

    - ``status`` is NOT written: the file's section (``- open:`` / ``- done:``
      / ``- skip:``) is the status authority, and parse() infers status from
      the section.
    - ``test`` is omitted when it equals ``id`` (the normal case; it only
      differs for suffixed error-to-test ids like ``gap_x_2``).  Consumers
      read ``test or id``, so a missing test falls back to the id.
    - ``fail_type``/``configs`` are failure-state fields: they are written
      only for open entries.  A done entry carries no failure record —
      writing one would be stale history (see legacy done entries that
      kept CONVERT_FAIL after moving to done).
    """
    d = {'id': e.id, 'kind': e.kind}
    if e.stem:
        d['stem'] = e.stem
    if e.test and e.test != e.id:
        d['test'] = e.test
    if e.status != 'done':
        if e.fail_type and e.fail_type != 'OTHER':
            # enum member → plain string for YAML (fall back to the raw
            # value for hand-constructed str entries in tests).
            d['fail_type'] = getattr(e.fail_type, 'value', e.fail_type)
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


def _coerce_status(value: str) -> TodoStatus:
    try:
        return TodoStatus(value)
    except ValueError:
        return TodoStatus.OPEN


def _coerce_fail_type(value: str) -> FailType:
    try:
        return FailType(value)
    except ValueError:
        return FailType.OTHER


def _from_dict(d: dict, section: str) -> Entry:
    """Build an Entry from a raw YAML mapping; status comes from the
    *section* the entry lives in (the only status authority — the file
    never carries per-entry ``status`` fields)."""
    return Entry(
        id=d['id'],
        status=_coerce_status(section),
        kind=d.get('kind', 'e2e_single'),
        stem=d.get('stem', ''),
        test=d.get('test', ''),
        fail_type=_coerce_fail_type(d.get('fail_type', 'OTHER')),
        configs=list(d.get('configs', [])),
        log_path=d.get('log_path', ''),
        created=d.get('created', ''),
        retries=d.get('retries', 0),
        body=d.get('body', ''),
    )


def parse_file(path: Path) -> list[Entry]:
    """Parse the sectioned YAML table from disk.  Any structural problem is fatal.

    Two layouts are accepted — sectioned list (``- open: [...]``, the
    writer's output) and sectioned dict (``open: [...]``).  The section
    name IS the status; an entry must NOT carry its own ``status`` field.
    """
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except yaml.YAMLError as e:
        raise TodoFormatError(f"{path.name} yaml parse error: {e}")
    if isinstance(data, list):
        # - open: [...]  - done: [...]  - skip: [...]
        raw_all: list[tuple] = []
        for i, item in enumerate(data):
            if not isinstance(item, dict) or len(item) != 1:
                raise TodoFormatError(
                    f"{path.name}: section #{i} must be a single-key mapping")
            section, section_raw = next(iter(item.items()))
            if not isinstance(section_raw, list):
                raise TodoFormatError(
                    f"{path.name}: '{section}' must be a list")
            raw_all += [(section, raw) for raw in section_raw]
        entries_raw: list[tuple] = raw_all
    elif isinstance(data, dict):
        sections = [(k, data.get(k)) for k in ('open', 'done', 'skip')]
        if not any(v for _, v in sections):
            raise TodoFormatError(f"{path.name}: missing "
                                  f"'open'/'done'/'skip' lists")
        entries_raw = []
        for section, section_raw in sections:
            if section_raw is None:
                continue
            if not isinstance(section_raw, list):
                raise TodoFormatError(
                    f"{path.name}: '{section}' must be a list")
            entries_raw += [(section, raw) for raw in section_raw]
    else:
        raise TodoFormatError(f"{path.name}: top level must be a list "
                              f"or a mapping")
    seen: set[str] = set()
    entries: list[Entry] = []
    for i, (section, raw) in enumerate(entries_raw):
        if not isinstance(raw, dict):
            raise TodoFormatError(
                f"{path.name}: entry #{i} must be a mapping")
        for f in REQUIRED_FIELDS:
            if f not in raw:
                raise TodoFormatError(
                    f"{path.name}: entry #{i} missing required field '{f}'")
        if section not in VALID_STATUS:
            raise TodoFormatError(
                f"{path.name}: entry '{raw['id']}' bad section: "
                f"{section}")
        if 'status' in raw:
            raise TodoFormatError(
                f"{path.name}: entry '{raw['id']}' carries a redundant "
                f"'status' field — the section is the status")
        if raw['kind'] not in VALID_KIND:
            raise TodoFormatError(
                f"{path.name}: entry '{raw['id']}' bad kind: "
                f"{raw['kind']}")
        if raw['id'] in seen:
            raise TodoFormatError(
                f"{path.name}: duplicate entry id: {raw['id']}")
        seen.add(raw['id'])
        entries.append(_from_dict(raw, section))
    return entries


def format_entries(entries: list[Entry], *,
                   updated: str | None = None,
                   generator: str = 'scripts_v2/test.py run') -> str:
    """Serialize *entries* into the exact sectioned YAML format."""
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
    ts = log.now_str() if updated is None else updated
    header = (f"# ALForce 待办列表 (v2) — open: {n_open}  "
              f"done: {n_done}  skip: {n_skip}\n"
              f"# updated: {ts}\n"
              f"# generator: {generator}\n")
    return header + yaml.safe_dump(sections, allow_unicode=True,
                                   sort_keys=False,
                                   default_flow_style=False)


def _ensure_synced(path: Path) -> store.Store:
    """Ensure the domain store reflects *path* before a read or mutation."""
    path = Path(path)
    db_path = store.db_path_for_artifact(path)
    s = store.get_store(db_path)
    resolved = path.resolve()
    if not path.exists():
        s.todo.replace_all([], updated=log.now_str())
        _LAST_TODO_PATH[db_path] = resolved
        return s
    if (store.file_matches_last_export(path)
            and _LAST_TODO_PATH.get(db_path) == resolved):
        return s
    entries = parse_file(path)
    updated, generator = store._parse_todo_header(path)
    s.todo.replace_all(
        entries,
        updated=updated or log.now_str(),
        generator=generator or store.DEFAULT_TODO_GENERATOR,
    )
    _LAST_TODO_PATH[db_path] = resolved
    return s


def parse(path: Path) -> list[Entry]:
    """Read the todo table from the domain store (synced with *path*).

    Missing file → empty list.  Any structural error on disk raises
    :class:`TodoFormatError`.
    """
    path = Path(path)
    if not path.exists():
        return []
    s = _ensure_synced(path)
    return s.todo.list_all()


def write(path: Path, entries: list[Entry]) -> None:
    """Persist *entries* into the domain store and atomically export *path*.

    Top level is a LIST of single-key mappings (``- open: [...]``, etc.)
    because editors only show fold arrows on list items — a plain
    ``open:`` mapping key does not fold.  Metadata lives in header
    comments; the stats line shows the state at a glance.
    """
    path = Path(path)
    db_path = store.db_path_for_artifact(path)
    s = store.get_store(db_path)
    s.todo.replace_all(entries, updated=log.now_str())
    s.export_todo(path)
    _LAST_TODO_PATH[db_path] = path.resolve()


def next_open(entries: list[Entry]) -> Entry | None:
    for e in entries:
        if e.status == 'open':
            return e
    return None


def mark_done(path: Path, entry_id: str) -> None:
    path = Path(path)
    s = _ensure_synced(path)
    s.todo.mark_done(entry_id)
    s.export_todo(path)


def mark_skip(path: Path, entry_id: str) -> None:
    path = Path(path)
    s = _ensure_synced(path)
    s.todo.mark_skip(entry_id)
    s.export_todo(path)


def mark_reopen(path: Path, entry_id: str) -> None:
    """Reopen a skipped entry (human decision) back to open."""
    path = Path(path)
    s = _ensure_synced(path)
    s.todo.mark_reopen(entry_id)
    s.export_todo(path)


def bump_retries(path: Path, entry_id: str) -> None:
    path = Path(path)
    s = _ensure_synced(path)
    s.todo.bump_retries(entry_id)
    s.export_todo(path)


def add_entry(path: Path, entry: Entry) -> bool:
    """Append *entry* if its id is not already present. Returns True if added."""
    path = Path(path)
    s = _ensure_synced(path)
    added = s.todo.add(entry)
    if added:
        s.export_todo(path)
    return added


def upsert_entry(path: Path, entry: Entry) -> None:
    """Register *entry* by id: overwrite the existing entry with the same
    id, or append if absent.

    A test file is globally unique (``tests/e2e_single/gap_foo.f`` can
    exist at most once), so a same-id todo entry necessarily refers to
    the same file — the new extraction's state (open + fresh failure)
    replaces the old one.  Creating a second, suffixed record (``gap_foo_2``)
    instead is broken: the suffixed id is not a real suite name, so
    incremental sync (apply_incremental_results filters by id) drops it
    and et_verify_tdd (which looks up ctx.et_entry_id) finds nothing.
    """
    path = Path(path)
    s = _ensure_synced(path)
    s.todo.upsert(entry)
    s.export_todo(path)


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
    now = log.now_str()

    result: list[Entry] = []
    for test, info in sorted(failures.items()):
        old = by_id.get(test)
        is_done = bool(old and old.status == 'done')
        result.append(Entry(
            id=test,
            status='done' if is_done else 'open',
            kind=info.get('kind', 'e2e_single'),
            stem=old.stem if old else '',
            # test == id here; a separate test field would be redundant
            test='',
            # failure state belongs to open entries only
            fail_type='OTHER' if is_done else info.get('fail_type', 'OTHER'),
            configs=[] if is_done else sorted(info.get('configs', [])),
            log_path=old.log_path if old else '',
            created=old.created if old else now,
            retries=old.retries if old else 0,
            body=old.body if old else '',
        ))
    for uid in sorted(unit_failures):
        old = by_id.get(uid)
        is_done = bool(old and old.status == 'done')
        result.append(Entry(
            id=uid,
            status='done' if is_done else 'open',
            kind='unit',
            stem=old.stem if old else '',
            # id == test name here too; keep test only when it differs
            test=old.test if old and old.test and old.test != uid else '',
            fail_type='OTHER' if is_done else 'UNIT',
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
MANAGED_KINDS = set(runner.ALL_KINDS)


def sync_with_results(entries: list[Entry], results: list,
                      known_tests: dict[str, str],
                      blacklist_tests: set[str]) -> list[Entry]:
    """Reconcile the full test-status table with the latest run results.

    todo_v2.md is the status table of ALL tests: every known test has an
    entry and ``run`` only moves entries between open/done/skip.

      - real failure in any config → open; all configs pass → done;
      - blacklisted tests (no real result) → skip;
      - newly discovered tests are appended with their result status;
      - entries whose test no longer exists are removed;
      - human-managed entries (kind outside MANAGED_KINDS, e.g.
        requirement) are never touched.

    *known_tests*: ``{test: kind}`` for every discovered test.
    *results*: RunResult-like objects (``status`` / ``config`` attrs).
    """
    # Per-test outcome from real results.  SKIP/NOT_FOUND are not real
    # outcomes: a SKIP is a blacklisted config (carries no signal) and
    # NOT_FOUND is a deleted test.  A test whose EVERY config is SKIPped
    # (common blacklist) has no real outcome → it is not in ``outcome`` and
    # falls through to the blacklist branch below.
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
    now = log.now_str()
    for e in managed:
        t = e.test or e.id
        if t in outcome:
            e.status = outcome[t]
            if outcome[t] == 'done':
                # done entries carry no failure state
                e.fail_type = 'OTHER'
                e.configs = []
            else:
                # Only REAL failures shape the remaining-failure set —
                # SKIP (blacklisted) / NOT_FOUND are not failures and
                # must not leak into configs/fail_type (same filter as
                # the `real` outcome above).
                fails = [r for r in by_test[t]
                         if r.status not in ('PASS', 'SKIP', 'NOT_FOUND')]
                if fails:
                    e.fail_type = fails[0].status
                    e.configs = sorted({r.config for r in fails})
        elif t in blacklist_tests:
            # Reached only when t has NO real outcome above — i.e. every
            # config was SKIPped (common blacklist) or NOT_FOUND.  A test
            # blacklisted on one compiler but with a real PASS/FAIL on
            # another is handled by the `outcome` branch above (open/done
            # per the real result), so it never lands here.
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
            kind=kind, stem='', test='', fail_type='OTHER', configs=[],
            log_path='', created=now, retries=0, body=''))

    return new_list + others


def apply_incremental_results(entries: list[Entry], results: list,
                              known_tests: dict[str, str],
                              blacklist_tests: set[str]) -> list[Entry]:
    """Merge a partial run's results into the table (per-config progress).

    Unlike :func:`sync_with_results` (full-table rebuild used by
    ``run``), this is called after every single-config / partial
    ``run`` so a pass on one config advances the entry without waiting
    for the full matrix:

      - PASS on ``config`` removes that config from the entry's
        remaining-failure ``configs``; when ``configs`` becomes empty the
        entry moves to ``done`` and ``fail_type`` is cleared.
      - non-PASS on ``config`` re-opens the entry (open or done), records
        the config and the failing status.  A done entry is reopened like
        any other: ``test.py run`` is the source of truth for current
        results, so a regression of a previously-fixed stem must surface
        in the table instead of being silently swallowed.
      - SKIP on ``config`` (blacklisted) drops that config from
        ``configs`` too — the runner SKIPs it unconditionally, so it can
        never be fixed by src/ and must not block the entry (sizeRev:
        the gfortran blacklist kept the historical open entry alive
        forever).  Empty ``configs`` converges to ``done`` like PASS.
      - entries with no result in this run are left untouched (partial
        runs must never clobber other tests' progress).
      - blacklisted tests with no real result become ``skip``; newly
        discovered tests are appended (blacklisted -> skip, else open).
    """
    now = log.now_str()
    managed = [e for e in entries if e.kind in MANAGED_KINDS]
    others = [e for e in entries if e.kind not in MANAGED_KINDS]
    by_id = {e.id: e for e in managed}
    touched: set[str] = set()

    for r in results:
        if getattr(r, 'status', '') == 'NOT_FOUND':
            continue
        t = r.test
        e = by_id.get(t)
        if e is None:
            e = Entry(
                id=t, status='open',
                kind=known_tests.get(t, 'e2e_single'),
                stem='', test='', fail_type='OTHER', configs=[],
                log_path='', created=now, retries=0, body='')
            by_id[t] = e
        cfg = r.config
        if r.status == 'SKIP':
            # Blacklisted config: the runner SKIPs it unconditionally, so
            # it can never be fixed by src/ — drop it from the
            # remaining-failure set instead of blocking the entry forever
            # (sizeRev: the gfortran blacklist left the historical open
            # entry untouched on every sync).  A real failure on another
            # config re-opens it on the next run.
            if cfg in e.configs:
                e.configs.remove(cfg)
            if not e.configs and e.status == 'open':
                e.status = 'done'
                e.fail_type = 'OTHER'
            continue
        touched.add(t)
        if r.status == 'PASS':
            if cfg in e.configs:
                e.configs.remove(cfg)
            if not e.configs:
                e.status = 'done'
                e.fail_type = 'OTHER'
        else:
            # A failing config re-opens the entry — whether it was open or
            # done.  done is not a seal against regression: test.py run is
            # the source of truth for current results, and a done entry
            # whose test now fails must be re-dispatched (a regression of a
            # previously-fixed stem).  The death-loop this historically
            # guarded against (a committed fix re-opened by a probe run
            # under experimental src/) is handled elsewhere by checking the
            # fix commit's existence (_entry_fix_committed) — not by
            # suppressing regressions here.
            if cfg not in e.configs:
                e.configs.append(cfg)
            e.status = 'open'
            e.fail_type = r.status

    # Blacklisted tests with no real result in this run → skip.
    for e in by_id.values():
        if e.id in blacklist_tests and e.id not in touched:
            e.status = 'skip'

    # Drop managed entries whose test no longer exists on disk: a deleted
    # test can never be touched by a run again, so its entry (open, done
    # or skip) would linger forever and a stale open entry would block the
    # loop.  Same semantics as sync_with_results, which rebuilds managed
    # entries from known_tests — the id must be a real suite name.
    by_id = {t: e for t, e in by_id.items() if t in known_tests}

    # Append newly discovered tests not yet in the table.
    existing = set(by_id)
    for t, kind in sorted(known_tests.items()):
        if t in existing:
            continue
        by_id[t] = Entry(
            id=t,
            status='skip' if t in blacklist_tests else 'open',
            kind=kind, stem='', test='', fail_type='OTHER', configs=[],
            log_path='', created=now, retries=0, body='')

    return list(by_id.values()) + others
