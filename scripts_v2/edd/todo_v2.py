"""todo_v2.md: Markdown + YAML-metadata todo list.

The YAML block is the machine truth; the prose below the header is for
humans and never parsed.  Format errors are fatal (never silently ignored),
so a corrupted file stops the loop instead of derailing it.

Layout::

    ### <id>

    ```yaml
    id: gap_ifp1g
    status: open          # open | done | skip
    kind: test_case       # test_case | unit_test | requirement
    stem: ifp1g
    test: gap_ifp1g
    fail_type: BUILD_FAIL # BUILD_FAIL|DIFF|TIMEOUT|CRASHED|F2C_FAIL|UNIT|OTHER
    configs: [i8_gfortran]
    log_path: ""
    created: "2026-08-06 10:57:24"
    retries: 0
    ```

    - [ ] human-readable prose (not parsed)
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
    """Raised when todo_v2.md violates the format contract."""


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


# ── Parsing / writing ─────────────────────────────────────────
def parse(path: Path) -> list[Entry]:
    """Parse todo_v2.md into entries. Raises TodoFormatError on any
    structural violation (missing YAML block, missing required field, ...).
    """
    if not path.exists():
        return []
    lines = path.read_text(encoding='utf-8').split('\n')

    entries: list[Entry] = []
    i = 0
    n = len(lines)
    while i < n:
        m = _HEADER_RE.match(lines[i].rstrip())
        if not m:
            i += 1
            continue
        entry_id = m.group(1).strip()
        # Find the yaml fence after this header (before the next header)
        j = i + 1
        while j < n and not _HEADER_RE.match(lines[j].rstrip()):
            if lines[j].strip() == _FENCE:
                break
            j += 1
        if j >= n or lines[j].strip() != _FENCE:
            raise TodoFormatError(
                f"entry '{entry_id}' has no ```yaml block after its header")
        # Collect yaml body
        k = j + 1
        yaml_lines = []
        while k < n and lines[k].strip() != _FENCE_CLOSE:
            yaml_lines.append(lines[k])
            k += 1
        if k >= n:
            raise TodoFormatError(f"entry '{entry_id}' yaml block is not closed")
        # Human prose after the yaml block, up to the next header
        body_lines = []
        kk = k + 1
        while kk < n and not _HEADER_RE.match(lines[kk].rstrip()):
            body_lines.append(lines[kk])
            kk += 1
        try:
            meta = yaml.safe_load('\n'.join(yaml_lines)) or {}
        except yaml.YAMLError as e:
            raise TodoFormatError(f"entry '{entry_id}' yaml parse error: {e}")
        if not isinstance(meta, dict):
            raise TodoFormatError(f"entry '{entry_id}' yaml block must be a mapping")
        for f in REQUIRED_FIELDS:
            if f not in meta:
                raise TodoFormatError(f"entry '{entry_id}' missing required field '{f}'")
        if meta['status'] not in VALID_STATUS:
            raise TodoFormatError(f"entry '{entry_id}' bad status: {meta['status']}")
        if meta['kind'] not in VALID_KIND:
            raise TodoFormatError(f"entry '{entry_id}' bad kind: {meta['kind']}")
        if meta.get('id') != entry_id:
            raise TodoFormatError(
                f"entry id mismatch: header '{entry_id}' vs yaml '{meta.get('id')}'")
        entries.append(Entry(
            id=meta['id'],
            status=meta['status'],
            kind=meta['kind'],
            stem=meta.get('stem', ''),
            test=meta.get('test', ''),
            fail_type=meta.get('fail_type', 'OTHER'),
            configs=list(meta.get('configs', [])),
            log_path=meta.get('log_path', ''),
            created=meta.get('created', ''),
            retries=int(meta.get('retries', 0)),
            body='\n'.join(body_lines).strip(),
        ))
        i = kk
    return entries


def _entry_block(e: Entry) -> str:
    yaml_text = yaml.safe_dump({
        'id': e.id, 'status': e.status, 'kind': e.kind,
        'stem': e.stem, 'test': e.test, 'fail_type': e.fail_type,
        'configs': e.configs, 'log_path': e.log_path,
        'created': e.created, 'retries': e.retries,
    }, sort_keys=False, allow_unicode=True).rstrip()
    return f"### {e.id}\n\n{_FENCE}\n{yaml_text}\n{_FENCE_CLOSE}\n"


def write(path: Path, entries: list[Entry]) -> None:
    """Serialize entries back to todo_v2.md (preserving order)."""
    parts = [
        "# DeepF2C 待办列表 (v2)",
        "",
        f"> 更新: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "> 生成: scripts_v2/test.py update",
        "",
    ]
    n_open = sum(1 for e in entries if e.status == 'open')
    n_done = sum(1 for e in entries if e.status == 'done')
    n_skip = sum(1 for e in entries if e.status == 'skip')
    parts += ["## 统计", "", f"- open: {n_open}", f"- done: {n_done}",
              f"- skip: {n_skip}", ""]
    parts.append("## open\n")
    for e in entries:
        if e.status == 'open':
            parts.append(_entry_block(e))
            if e.body:
                parts.append(e.body)
            parts.append("")
    parts.append("## done\n")
    for e in entries:
        if e.status == 'done':
            parts.append(_entry_block(e))
            parts.append("")
    parts.append("## skip\n")
    for e in entries:
        if e.status == 'skip':
            parts.append(_entry_block(e))
            parts.append("")
    path.write_text('\n'.join(parts), encoding='utf-8')


# ── Queries / mutations ───────────────────────────────────────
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
