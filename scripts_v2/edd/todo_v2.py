"""Todo status table backed by ``Store.todo`` in ``state.db``."""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from alcorpora.verify import log
from . import runner
from . import store


class TodoStatus(str, Enum):
    """Lifecycle status stored in the todo table."""
    PENDING = 'pending'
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
    corpus: str = ''
    stage: str = ''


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


def _store_for(path: Path) -> store.Store:
    return store.get_store(path)


def parse(path: Path) -> list[Entry]:
    """Read the todo table from the domain store."""
    return _store_for(path).todo.list_all()


def write(path: Path, entries: list[Entry]) -> None:
    """Persist *entries* into the domain store."""
    _store_for(path).todo.replace_all(entries, updated=log.now_str())


def next_open(entries: list[Entry]) -> Entry | None:
    for e in entries:
        if e.status == 'open':
            return e
    return None


def mark_done(path: Path, entry_id: str) -> None:
    _store_for(path).todo.mark_done(entry_id)


def mark_skip(path: Path, entry_id: str) -> None:
    _store_for(path).todo.mark_skip(entry_id)


def mark_reopen(path: Path, entry_id: str) -> None:
    """Reopen a skipped entry (human decision) back to open."""
    _store_for(path).todo.mark_reopen(entry_id)


def bump_retries(path: Path, entry_id: str) -> None:
    _store_for(path).todo.bump_retries(entry_id)


def add_entry(path: Path, entry: Entry) -> bool:
    """Append *entry* if its id is not already present. Returns True if added."""
    return _store_for(path).todo.add(entry)


def upsert_entry(path: Path, entry: Entry) -> None:
    """Register *entry* by id: overwrite the existing entry with the same
    id, or append if absent.
    """
    _store_for(path).todo.upsert(entry)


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
                      blacklist_tests: set[str],
                      expected_configs: set[str] | None = None,
                      keep_open_ids: set[str] | None = None,
                      blacklist_by_group: dict[str, set[str]] | None = None,
                      passed_ids: set[str] | None = None) -> list[Entry]:
    """Reconcile the full test-status table with the latest run results.

    The todo table covers all tests. Every known test has an
    entry and ``run`` only moves entries between pending/open/done/skip.

      - real failure in any config → open; all configs pass → done (unless listed
        in *keep_open_ids*, or missing a non-blacklisted config in *expected_configs*);
      - blacklisted tests (no real result) → skip;
      - newly discovered tests are appended with their result status;
      - entries whose test no longer exists are removed;
      - human-managed entries (kind outside MANAGED_KINDS, e.g.
        requirement) are never touched.

    *known_tests*: ``{test: kind}`` for every discovered test.
    *results*: RunResult-like objects (``status`` / ``config`` attrs).
    """
    keep_open = set(keep_open_ids or ())
    exp_cfgs = set(expected_configs or ())
    bl_groups = blacklist_by_group or {}

    def _missing_expected_configs(t: str, real_results: list,
                                  all_results: list) -> list[str]:
        if not exp_cfgs or known_tests.get(t) == 'unit':
            return []
        present = {getattr(r, 'config', '') for r in real_results}
        missing: list[str] = []
        for cfg in sorted(exp_cfgs):
            if cfg in present:
                continue
            if any(
                getattr(r, 'config', '') == cfg
                and getattr(r, 'status', '') == 'SKIP'
                and getattr(r, 'detail', '') == runner.NOT_APPLICABLE_DETAIL
                for r in all_results
            ):
                continue
            width, _, fc = cfg.partition('_')
            if (
                t in blacklist_tests
                or (fc and t in bl_groups.get(fc, ()))
                or (width and t in bl_groups.get(width, ()))
            ):
                continue
            missing.append(cfg)
        return missing

    # Per-test outcome from real results.  SKIP/NOT_FOUND are not real
    # outcomes: a SKIP is a blacklisted config (carries no signal) and
    # NOT_FOUND is a deleted test.  A test whose EVERY config is SKIPped
    # (common blacklist) has no real outcome → it is not in ``outcome`` and
    # falls through to the blacklist branch below.
    by_test: dict[str, list] = {}
    for r in results:
        by_test.setdefault(r.test, []).append(r)
    outcome: dict[str, str] = {}
    missing_cfgs_by_test: dict[str, list[str]] = {}
    for t, rs in by_test.items():
        real = [r for r in rs
                if getattr(r, 'status', '') not in ('SKIP', 'NOT_FOUND')]
        if not real:
            continue
        if any(r.status != 'PASS' for r in real):
            outcome[t] = 'open'
        else:
            missing_cfgs = _missing_expected_configs(t, real, rs)
            if missing_cfgs:
                outcome[t] = 'open'
                missing_cfgs_by_test[t] = missing_cfgs
            else:
                outcome[t] = 'done'

    if passed_ids is not None:
        passed_ids.update(t for t, st_out in outcome.items() if st_out == 'done')

    managed = [e for e in entries if e.kind in MANAGED_KINDS]
    others = [e for e in entries if e.kind not in MANAGED_KINDS]

    new_list: list[Entry] = []
    now = log.now_str()
    existing = {e.test or e.id for e in managed}
    managed.extend(Entry(id=t, kind=kind, created=now)
                   for t, kind in sorted(known_tests.items()) if t not in existing)
    for e in managed:
        t = e.test or e.id
        if t in outcome:
            if t in keep_open:
                e.status = 'open'
                if outcome[t] == 'done':
                    e.fail_type = 'OTHER'
                    e.configs = []
                else:
                    fails = [r for r in by_test[t]
                             if r.status not in ('PASS', 'SKIP', 'NOT_FOUND')]
                    e.fail_type = fails[0].status if fails else 'OTHER'
                    e.configs = sorted({r.config for r in fails} | set(missing_cfgs_by_test.get(t, ())))
            else:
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
                        e.configs = sorted({r.config for r in fails} | set(missing_cfgs_by_test.get(t, ())))
                    elif missing_cfgs_by_test.get(t):
                        e.fail_type = 'OTHER'
                        e.configs = list(missing_cfgs_by_test[t])
        elif t in blacklist_tests:
            # Reached only when t has NO real outcome above — i.e. every
            # config was SKIPped (common blacklist) or NOT_FOUND.  A test
            # blacklisted on one compiler but with a real PASS/FAIL on
            # another is handled by the `outcome` branch above (open/done
            # per the real result), so it never lands here.
            e.status = 'skip'
        elif t in known_tests:
            e.status = 'pending'
        else:
            continue  # No result and no longer discoverable.
        new_list.append(e)

    return new_list + others


def apply_incremental_results(entries: list[Entry], results: list,
                              known_tests: dict[str, str],
                              blacklist_tests: set[str],
                              keep_open_ids: set[str] | None = None) -> list[Entry]:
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
    keep_open = set(keep_open_ids or ())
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
                id=t, status='pending',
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
            status='skip' if t in blacklist_tests else 'pending',
            kind=kind, stem='', test='', fail_type='OTHER', configs=[],
            log_path='', created=now, retries=0, body='')

    for t, e in by_id.items():
        if t in keep_open and e.status == 'done':
            e.status = 'open'

    return list(by_id.values()) + others
