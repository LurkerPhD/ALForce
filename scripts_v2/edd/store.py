"""SQLite domain store for ALForce harness state (P1).

Single global database at ``<repo>/.alforce/state.db`` (overridable via
``ALFORCE_DB_PATH`` or an explicit ``db_path`` argument).  Runs in WAL mode
with ``busy_timeout = 30000`` and ``foreign_keys = ON``.  Every mutating
operation executes inside a short ``BEGIN IMMEDIATE`` transaction so concurrent
processes serialize cleanly without ``SQLITE_BUSY`` upgrade failures.

Read-only views (``todo_v2.yml`` and ``<target>/f2c_state.json``) are exported
atomically via temp-file + ``os.replace`` in the exact format existing tools
expect.
"""

import atexit
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from alcorpora.verify import log
from . import config

SCHEMA_VERSION = 1
DB_ENV_VAR = 'ALFORCE_DB_PATH'
DEFAULT_TODO_GENERATOR = 'scripts_v2/test.py run'
BASELINE_KEY = 'baseline/baseline'

_SCHEMA_PATH = Path(__file__).resolve().parent / 'store_schema.sql'
_TODO_UPDATED_RE = re.compile(r'^#\s*updated:\s*(.+?)\s*$')
_TODO_GENERATOR_RE = re.compile(r'^#\s*generator:\s*(.+?)\s*$')
_LEGACY_STATE_ALIAS = {'FAIL': 'BUILD_FAIL'}

# Process-local store cache keyed by (pid, resolved_db_path).
_STORE_CACHE: dict[tuple[int, int, Path], 'Store'] = {}
_STORE_CACHE_LOCK = threading.Lock()
# Last atomic export signature keyed by resolved artifact path: (mtime_ns, size).
_EXPORT_SIGS: dict[Path, tuple[int, int]] = {}


def default_db_path() -> Path:
    """Resolve the default SQLite database path at call time."""
    env = os.environ.get(DB_ENV_VAR, '').strip()
    if env:
        return Path(env).expanduser().resolve()
    return (config.PROJECT_ROOT / '.alforce' / 'state.db').resolve()


def db_path_for_artifact(artifact_path: Path) -> Path:
    """Resolve the database path associated with *artifact_path*.

    When ``ALFORCE_DB_PATH`` is set, always honor it.  When *artifact_path*
    lives under ``PROJECT_ROOT``, use the global ``<repo>/.alforce/state.db``.
    Otherwise (e.g. pytest ``tmp_path``), isolate state in a sibling
    ``.alforce/state.db`` so tests never pollute the repository database.
    """
    env = os.environ.get(DB_ENV_VAR, '').strip()
    if env:
        return Path(env).expanduser().resolve()
    resolved = artifact_path.resolve()
    root = config.PROJECT_ROOT.resolve()
    try:
        resolved.relative_to(root)
        return (root / '.alforce' / 'state.db').resolve()
    except ValueError:
        return (resolved.parent / '.alforce' / 'state.db').resolve()


def corpus_name_for_state_path(state_path: Path) -> str:
    """Derive a stable corpus identifier from an ``f2c_state.json`` path."""
    target = state_path.resolve().parent
    root = config.PROJECT_ROOT.resolve()
    if target.parent == root:
        return target.name
    return str(target)


def atomic_write_text(path: Path, text: str,
                      encoding: str = 'utf-8') -> tuple[int, int]:
    """Atomically write *text* to *path* using temp file + ``os.replace``.

    Returns ``(st_mtime_ns, st_size)`` of the committed file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=f'.{path.name}.',
        suffix='.tmp',
    )
    try:
        with os.fdopen(fd, 'w', encoding=encoding) as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    st_info = path.stat()
    sig = (st_info.st_mtime_ns, st_info.st_size)
    _EXPORT_SIGS[path.resolve()] = sig
    return sig


def file_matches_last_export(path: Path) -> bool:
    """Return True iff *path* still has the exact (mtime_ns, size) we wrote."""
    resolved = path.resolve()
    expected = _EXPORT_SIGS.get(resolved)
    if expected is None or not path.exists():
        return False
    try:
        st_info = path.stat()
    except OSError:
        return False
    return (st_info.st_mtime_ns, st_info.st_size) == expected


def _parse_todo_header(path: Path) -> tuple[str, str]:
    """Extract ``(updated, generator)`` from ``todo_v2.yml`` header comments."""
    updated = ''
    generator = ''
    try:
        with path.open('r', encoding='utf-8') as fh:
            for _ in range(10):
                line = fh.readline()
                if not line or not line.startswith('#'):
                    break
                m_upd = _TODO_UPDATED_RE.match(line)
                if m_upd:
                    updated = m_upd.group(1)
                    continue
                m_gen = _TODO_GENERATOR_RE.match(line)
                if m_gen:
                    generator = m_gen.group(1)
    except OSError:
        pass
    return updated, generator


class _MetaRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    def get(self, key: str, default: str = '') -> str:
        row = self._s.conn.execute(
            'SELECT value FROM meta WHERE key = ?', (key,),
        ).fetchone()
        return row['value'] if row is not None else default

    def set(self, key: str, value: str) -> None:
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO meta(key, value) VALUES (?, ?) '
                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
                (key, str(value)),
            )

    def schema_version(self) -> int:
        raw = self.get('schema_version', '0')
        try:
            return int(raw)
        except ValueError:
            return 0


class _CorpusRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    def ensure(self, name: str, *, target_dir: str = '',
               updated: str = '') -> None:
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, target_dir, updated) '
                'VALUES (?, ?, ?) '
                'ON CONFLICT(name) DO UPDATE SET '
                'target_dir = CASE WHEN excluded.target_dir != "" '
                'THEN excluded.target_dir ELSE corpus.target_dir END, '
                'updated = CASE WHEN excluded.updated != "" '
                'THEN excluded.updated ELSE corpus.updated END',
                (name, target_dir, updated),
            )

    def get(self, name: str) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT name, target_dir, origin_fingerprint, origin_ok, updated '
            'FROM corpus WHERE name = ?',
            (name,),
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d['origin_ok'] = bool(d['origin_ok'])
        return d

    def list_all(self) -> list[dict[str, Any]]:
        rows = self._s.conn.execute(
            'SELECT name, target_dir, origin_fingerprint, origin_ok, updated '
            'FROM corpus ORDER BY name',
        ).fetchall()
        out = []
        for row in rows:
            d = dict(row)
            d['origin_ok'] = bool(d['origin_ok'])
            out.append(d)
        return out

    def set_origin(self, name: str, fingerprint: str, ok: bool, *,
                   updated: str | None = None) -> None:
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, origin_fingerprint, origin_ok, updated) '
                'VALUES (?, ?, ?, ?) '
                'ON CONFLICT(name) DO UPDATE SET '
                'origin_fingerprint = excluded.origin_fingerprint, '
                'origin_ok = excluded.origin_ok, '
                'updated = excluded.updated',
                (name, fingerprint, int(bool(ok)), ts),
            )

    def set_updated(self, name: str, updated: str) -> None:
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, updated) VALUES (?, ?) '
                'ON CONFLICT(name) DO UPDATE SET updated = excluded.updated',
                (name, updated),
            )

    def delete(self, name: str) -> None:
        with self._s.tx():
            self._s.conn.execute('DELETE FROM corpus WHERE name = ?', (name,))


class _StemsRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    def get_all(self, corpus: str) -> dict[str, str]:
        """Return ``{stem: status}`` in stored order, excluding virtual keys."""
        rows = self._s.conn.execute(
            'SELECT stem, status FROM stems '
            'WHERE corpus = ? AND status != "" AND stem != ? '
            'ORDER BY sort_order, stem',
            (corpus, BASELINE_KEY),
        ).fetchall()
        return {row['stem']: row['status'] for row in rows}

    def get(self, corpus: str, stem: str) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT corpus, stem, status, fix_attempts, sort_order, updated '
            'FROM stems WHERE corpus = ? AND stem = ?',
            (corpus, stem),
        ).fetchone()
        return dict(row) if row is not None else None

    def set_status(self, corpus: str, stem: str, status: str, *,
                   updated: str | None = None) -> None:
        ts = log.now_str() if updated is None else updated
        val = getattr(status, 'value', str(status))
        with self._s.tx():
            self._s.corpus.ensure(corpus, updated=ts)
            existing = self._s.conn.execute(
                'SELECT sort_order FROM stems WHERE corpus = ? AND stem = ?',
                (corpus, stem),
            ).fetchone()
            if existing is not None:
                self._s.conn.execute(
                    'UPDATE stems SET status = ?, updated = ? '
                    'WHERE corpus = ? AND stem = ?',
                    (val, ts, corpus, stem),
                )
            else:
                max_row = self._s.conn.execute(
                    'SELECT COALESCE(MAX(sort_order), -1) AS m '
                    'FROM stems WHERE corpus = ?',
                    (corpus,),
                ).fetchone()
                next_order = int(max_row['m']) + 1
                self._s.conn.execute(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, ?, 0, ?, ?)',
                    (corpus, stem, val, next_order, ts),
                )
            self._s.corpus.set_updated(corpus, ts)

    def replace_all(self, corpus: str, stem_status: dict[str, str], *,
                    updated: str | None = None,
                    target_dir: str = '',
                    preserve_fix_attempts: bool = True) -> None:
        """Atomically replace a corpus's stem status table, preserving key order."""
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.corpus.ensure(corpus, target_dir=target_dir, updated=ts)
            prev_attempts: dict[str, int] = {}
            if preserve_fix_attempts:
                rows = self._s.conn.execute(
                    'SELECT stem, fix_attempts FROM stems '
                    'WHERE corpus = ? AND fix_attempts > 0',
                    (corpus,),
                ).fetchall()
                prev_attempts = {r['stem']: int(r['fix_attempts']) for r in rows}

            # Keep virtual baseline fix_attempts row intact if present.
            self._s.conn.execute(
                'DELETE FROM stems WHERE corpus = ? AND stem != ?',
                (corpus, BASELINE_KEY),
            )
            params = []
            for idx, (stem, status) in enumerate(stem_status.items()):
                if stem == BASELINE_KEY:
                    continue
                val = getattr(status, 'value', str(status))
                attempts = prev_attempts.get(stem, 0)
                params.append((corpus, stem, val, attempts, idx, ts))
            if params:
                self._s.conn.executemany(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, ?, ?, ?, ?)',
                    params,
                )
            self._s.corpus.set_updated(corpus, ts)

    def get_fix_attempts(self, corpus: str) -> dict[str, int]:
        rows = self._s.conn.execute(
            'SELECT stem, fix_attempts FROM stems '
            'WHERE corpus = ? AND fix_attempts > 0',
            (corpus,),
        ).fetchall()
        return {row['stem']: int(row['fix_attempts']) for row in rows}

    def get_fix_attempt(self, corpus: str, stem: str) -> int:
        row = self._s.conn.execute(
            'SELECT fix_attempts FROM stems WHERE corpus = ? AND stem = ?',
            (corpus, stem),
        ).fetchone()
        return int(row['fix_attempts']) if row is not None else 0

    def set_fix_attempt(self, corpus: str, stem: str, attempts: int) -> None:
        ts = log.now_str()
        val = int(attempts)
        with self._s.tx():
            self._s.corpus.ensure(corpus)
            existing = self._s.conn.execute(
                'SELECT 1 FROM stems WHERE corpus = ? AND stem = ?',
                (corpus, stem),
            ).fetchone()
            if existing is not None:
                self._s.conn.execute(
                    'UPDATE stems SET fix_attempts = ?, updated = ? '
                    'WHERE corpus = ? AND stem = ?',
                    (val, ts, corpus, stem),
                )
            else:
                # Virtual or not-yet-saved stem: status="" keeps it out of
                # f2c_state.json exports while persisting fix_attempts.
                self._s.conn.execute(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, "", ?, -1, ?)',
                    (corpus, stem, val, ts),
                )

    def bump_fix_attempt(self, corpus: str, stem: str) -> int:
        with self._s.tx():
            cur = self.get_fix_attempt(corpus, stem)
            nxt = cur + 1
            self.set_fix_attempt(corpus, stem, nxt)
            return nxt

    def reset_fix_attempts(self, corpus: str) -> None:
        with self._s.tx():
            self._s.conn.execute(
                'UPDATE stems SET fix_attempts = 0 WHERE corpus = ?',
                (corpus,),
            )


class _TodoRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> Any:
        from . import todo_v2
        return todo_v2.Entry(
            id=row['id'],
            status=todo_v2._coerce_status(row['status']),
            kind=row['kind'],
            stem=row['stem'],
            test=row['test'],
            fail_type=todo_v2._coerce_fail_type(row['fail_type']),
            configs=json.loads(row['configs_json']) if row['configs_json'] else [],
            log_path=row['log_path'],
            created=row['created'],
            retries=int(row['retries']),
            body=row['body'],
        )

    @staticmethod
    def _entry_params(entry: Any, updated: str) -> tuple:
        status = getattr(entry.status, 'value', str(entry.status))
        fail_type = getattr(entry.fail_type, 'value', str(entry.fail_type))
        return (
            entry.id,
            status,
            entry.kind,
            entry.stem,
            entry.test,
            fail_type,
            json.dumps(list(entry.configs)),
            entry.log_path,
            entry.created,
            int(entry.retries),
            entry.body,
            updated,
        )

    def list_all(self) -> list[Any]:
        rows = self._s.conn.execute(
            'SELECT id, status, kind, stem, test, fail_type, configs_json, '
            'log_path, created, retries, body FROM todo '
            'ORDER BY CASE status '
            '  WHEN "open" THEN 0 '
            '  WHEN "done" THEN 1 '
            '  WHEN "skip" THEN 2 '
            '  ELSE 9 END, id',
        ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def get(self, entry_id: str) -> Any | None:
        row = self._s.conn.execute(
            'SELECT id, status, kind, stem, test, fail_type, configs_json, '
            'log_path, created, retries, body FROM todo WHERE id = ?',
            (entry_id,),
        ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def next_open(self) -> Any | None:
        row = self._s.conn.execute(
            'SELECT id, status, kind, stem, test, fail_type, configs_json, '
            'log_path, created, retries, body FROM todo '
            'WHERE status = "open" ORDER BY id LIMIT 1',
        ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def upsert(self, entry: Any, *, updated: str | None = None) -> None:
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO todo(id, status, kind, stem, test, fail_type, '
                'configs_json, log_path, created, retries, body, updated) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(id) DO UPDATE SET '
                'status = excluded.status, kind = excluded.kind, '
                'stem = excluded.stem, test = excluded.test, '
                'fail_type = excluded.fail_type, '
                'configs_json = excluded.configs_json, '
                'log_path = excluded.log_path, created = excluded.created, '
                'retries = excluded.retries, body = excluded.body, '
                'updated = excluded.updated',
                self._entry_params(entry, ts),
            )
            self._s.meta.set('todo_updated', ts)

    def add(self, entry: Any, *, updated: str | None = None) -> bool:
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            cur = self._s.conn.execute(
                'INSERT OR IGNORE INTO todo(id, status, kind, stem, test, '
                'fail_type, configs_json, log_path, created, retries, body, '
                'updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                self._entry_params(entry, ts),
            )
            added = cur.rowcount > 0
            if added:
                self._s.meta.set('todo_updated', ts)
            return added

    def replace_all(self, entries: list[Any], *, updated: str | None = None,
                    generator: str | None = None) -> None:
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.conn.execute('DELETE FROM todo')
            if entries:
                self._s.conn.executemany(
                    'INSERT INTO todo(id, status, kind, stem, test, fail_type, '
                    'configs_json, log_path, created, retries, body, updated) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [self._entry_params(e, ts) for e in entries],
                )
            self._s.meta.set('todo_updated', ts)
            if generator is not None:
                self._s.meta.set('todo_generator', generator)

    def _set_status(self, entry_id: str, status: str) -> None:
        from . import todo_v2
        ts = log.now_str()
        with self._s.tx():
            cur = self._s.conn.execute(
                'UPDATE todo SET status = ?, updated = ? WHERE id = ?',
                (status, ts, entry_id),
            )
            if cur.rowcount == 0:
                raise todo_v2.TodoFormatError(f"entry not found: {entry_id}")
            self._s.meta.set('todo_updated', ts)

    def mark_done(self, entry_id: str) -> None:
        self._set_status(entry_id, 'done')

    def mark_skip(self, entry_id: str) -> None:
        self._set_status(entry_id, 'skip')

    def mark_reopen(self, entry_id: str) -> None:
        self._set_status(entry_id, 'open')

    def bump_retries(self, entry_id: str) -> int:
        from . import todo_v2
        ts = log.now_str()
        with self._s.tx():
            cur = self._s.conn.execute(
                'UPDATE todo SET retries = retries + 1, updated = ? '
                'WHERE id = ?',
                (ts, entry_id),
            )
            if cur.rowcount == 0:
                raise todo_v2.TodoFormatError(f"entry not found: {entry_id}")
            row = self._s.conn.execute(
                'SELECT retries FROM todo WHERE id = ?', (entry_id,),
            ).fetchone()
            self._s.meta.set('todo_updated', ts)
            return int(row['retries'])

    def delete(self, entry_id: str) -> bool:
        ts = log.now_str()
        with self._s.tx():
            cur = self._s.conn.execute(
                'DELETE FROM todo WHERE id = ?', (entry_id,),
            )
            if cur.rowcount > 0:
                self._s.meta.set('todo_updated', ts)
                return True
            return False


class _UnitsRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d['result'] = json.loads(d['result_json']) if d['result_json'] else {}
        return d

    def get(self, unit_key: str) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
            'result_json, git_commit, agent_pgid, agent_started, started, '
            'finished FROM units WHERE unit_key = ?',
            (unit_key,),
        ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_by_workflow(self, workflow_id: str,
                         run_id: str | None = None) -> list[dict[str, Any]]:
        if run_id is None:
            rows = self._s.conn.execute(
                'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
                'result_json, git_commit, agent_pgid, agent_started, started, '
                'finished FROM units WHERE workflow_id = ? ORDER BY started',
                (workflow_id,),
            ).fetchall()
        else:
            rows = self._s.conn.execute(
                'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
                'result_json, git_commit, agent_pgid, agent_started, started, '
                'finished FROM units WHERE workflow_id = ? AND run_id = ? '
                'ORDER BY started',
                (workflow_id, run_id),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def start(self, unit_key: str, *, workflow_id: str = '', run_id: str = '',
              kind: str = '', attempt: int = 1,
              agent_pgid: int | None = None, agent_started: str = '',
              started: str | None = None) -> None:
        ts = log.now_str() if started is None else started
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO units(unit_key, workflow_id, run_id, kind, '
                'status, attempt, result_json, git_commit, agent_pgid, '
                'agent_started, started, finished) '
                'VALUES (?, ?, ?, ?, "running", ?, "{}", "", ?, ?, ?, "") '
                'ON CONFLICT(unit_key) DO UPDATE SET '
                'workflow_id = excluded.workflow_id, '
                'run_id = excluded.run_id, '
                'kind = excluded.kind, '
                'status = "running", '
                'attempt = excluded.attempt, '
                'agent_pgid = excluded.agent_pgid, '
                'agent_started = excluded.agent_started, '
                'started = excluded.started, '
                'finished = ""',
                (unit_key, workflow_id, run_id, kind, int(attempt),
                 agent_pgid, agent_started, ts),
            )

    def finish(self, unit_key: str, *, status: str = 'completed',
               result: dict[str, Any] | None = None,
               git_commit: str = '', finished: str | None = None) -> None:
        ts = log.now_str() if finished is None else finished
        res_json = json.dumps(result if result is not None else {})
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO units(unit_key, status, result_json, git_commit, '
                'agent_pgid, finished) VALUES (?, ?, ?, ?, NULL, ?) '
                'ON CONFLICT(unit_key) DO UPDATE SET '
                'status = excluded.status, '
                'result_json = excluded.result_json, '
                'git_commit = CASE WHEN excluded.git_commit != "" '
                'THEN excluded.git_commit ELSE units.git_commit END, '
                'agent_pgid = NULL, '
                'finished = excluded.finished',
                (unit_key, status, res_json, git_commit, ts),
            )

    def set_agent_pgid(self, unit_key: str, pgid: int | None,
                       agent_started: str | None = None) -> None:
        started = log.now_str() if (agent_started is None and pgid is not None) else (agent_started or '')
        with self._s.tx():
            self._s.conn.execute(
                'UPDATE units SET agent_pgid = ?, agent_started = ? '
                'WHERE unit_key = ?',
                (pgid, started, unit_key),
            )

    def running_with_pgid(self) -> list[dict[str, Any]]:
        rows = self._s.conn.execute(
            'SELECT unit_key, workflow_id, run_id, kind, status, attempt, '
            'result_json, git_commit, agent_pgid, agent_started, started, '
            'finished FROM units WHERE agent_pgid IS NOT NULL',
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]


class _EventsRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    def emit(self, kind: str, data: dict[str, Any] | None = None, *,
             run_id: str = '', workflow_id: str = '', unit_key: str = '',
             span: str = '', ts: str | None = None) -> int:
        now = log.now_str() if ts is None else ts
        payload = json.dumps(data if data is not None else {})
        with self._s.tx():
            cur = self._s.conn.execute(
                'INSERT INTO events(ts, run_id, workflow_id, unit_key, span, '
                'kind, data_json) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (now, run_id, workflow_id, unit_key, span, kind, payload),
            )
            return int(cur.lastrowid)

    def query(self, *, run_id: str | None = None,
              workflow_id: str | None = None,
              unit_key: str | None = None,
              kind: str | None = None,
              since_id: int = 0,
              limit: int = 1000) -> list[dict[str, Any]]:
        rows = self._s.conn.execute(
            'SELECT id, ts, run_id, workflow_id, unit_key, span, kind, data_json '
            'FROM events '
            'WHERE id > ? '
            '  AND (? IS NULL OR run_id = ?) '
            '  AND (? IS NULL OR workflow_id = ?) '
            '  AND (? IS NULL OR unit_key = ?) '
            '  AND (? IS NULL OR kind = ?) '
            'ORDER BY id LIMIT ?',
            (
                int(since_id),
                run_id, run_id,
                workflow_id, workflow_id,
                unit_key, unit_key,
                kind, kind,
                int(limit),
            ),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['data'] = json.loads(d['data_json']) if d['data_json'] else {}
            out.append(d)
        return out


class _BisectRepo:
    """Persistent bisect DFS state repository (replaces ``bisect_ckpt.json``)."""

    def __init__(self, store: 'Store'):
        self._s = store

    def load(self, corpus: str) -> dict[str, Any] | None:
        """Load persisted bisect state for *corpus*, or ``None`` if absent."""
        row = self._s.conn.execute(
            'SELECT corpus, clean_json, suspect_json, bad_json, pending_json, '
            'batch_queue_json, layer_queue_json, timeout_retried_json, '
            'cur_converted_json, bisect_log_seq, all_cpp_probe_passed, updated '
            'FROM bisect_state WHERE corpus = ?',
            (corpus,),
        ).fetchone()
        if row is None:
            return None

        raw_bq = json.loads(row['batch_queue_json']) if row['batch_queue_json'] else []
        batch_queue: list[tuple[list[str], int, int | None]] = [
            (
                list(item[0]),
                int(item[1]),
                (None if item[2] is None else int(item[2])),
            )
            for item in raw_bq
        ]

        raw_lq = json.loads(row['layer_queue_json']) if row['layer_queue_json'] else []
        layer_queue: list[tuple[int, list[str]]] = [
            (int(item[0]), list(item[1]))
            for item in raw_lq
        ]

        raw_tr = (
            json.loads(row['timeout_retried_json'])
            if row['timeout_retried_json']
            else []
        )
        timeout_retried: set[tuple[tuple[str, ...], int]] = {
            (tuple(str(s) for s in item[0]), int(item[1]))
            for item in raw_tr
        }

        cur_conv_raw = row['cur_converted_json']
        cur_converted: set[str] | None = (
            None if cur_conv_raw is None else set(json.loads(cur_conv_raw))
        )

        return {
            'corpus': row['corpus'],
            'clean': set(json.loads(row['clean_json']) if row['clean_json'] else []),
            'suspect': list(json.loads(row['suspect_json']) if row['suspect_json'] else []),
            'bad': set(json.loads(row['bad_json']) if row['bad_json'] else []),
            'pending': list(json.loads(row['pending_json']) if row['pending_json'] else []),
            'batch_queue': batch_queue,
            'layer_queue': layer_queue,
            'timeout_retried': timeout_retried,
            'cur_converted': cur_converted,
            'bisect_log_seq': int(row['bisect_log_seq']),
            'all_cpp_probe_passed': bool(row['all_cpp_probe_passed']),
            'updated': str(row['updated'] or ''),
        }

    def save(
        self,
        corpus: str,
        state_dict: dict[str, Any],
        *,
        ckpt_path: Path | str | None = None,
        updated: str | None = None,
    ) -> None:
        """Persist bisect state atomically and optionally export read-only ``bisect_ckpt.json``."""
        ts = log.now_str() if updated is None else updated
        clean_list = sorted(state_dict.get('clean') or ())
        suspect_list = list(state_dict.get('suspect') or ())
        bad_list = sorted(state_dict.get('bad') or ())
        pending_list = list(state_dict.get('pending') or ())

        bq_serial = [
            [list(b), int(lvl), (None if parent is None else int(parent))]
            for b, lvl, parent in (state_dict.get('batch_queue') or ())
        ]
        lq_serial = [
            [int(layer_idx), list(keys)]
            for layer_idx, keys in (state_dict.get('layer_queue') or ())
        ]
        tr_serial = sorted(
            [
                [list(stems), int(lvl)]
                for stems, lvl in (state_dict.get('timeout_retried') or ())
            ],
            key=lambda x: (x[1], x[0]),
        )

        cur_conv = state_dict.get('cur_converted', None)
        cur_conv_json = (
            None if cur_conv is None else json.dumps(sorted(cur_conv))
        )
        log_seq = int(state_dict.get('bisect_log_seq', 0))
        all_cpp_passed = int(bool(state_dict.get('all_cpp_probe_passed', False)))

        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO bisect_state('
                'corpus, clean_json, suspect_json, bad_json, pending_json, '
                'batch_queue_json, layer_queue_json, timeout_retried_json, '
                'cur_converted_json, bisect_log_seq, all_cpp_probe_passed, updated'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(corpus) DO UPDATE SET '
                'clean_json = excluded.clean_json, '
                'suspect_json = excluded.suspect_json, '
                'bad_json = excluded.bad_json, '
                'pending_json = excluded.pending_json, '
                'batch_queue_json = excluded.batch_queue_json, '
                'layer_queue_json = excluded.layer_queue_json, '
                'timeout_retried_json = excluded.timeout_retried_json, '
                'cur_converted_json = excluded.cur_converted_json, '
                'bisect_log_seq = excluded.bisect_log_seq, '
                'all_cpp_probe_passed = excluded.all_cpp_probe_passed, '
                'updated = excluded.updated',
                (
                    corpus,
                    json.dumps(clean_list),
                    json.dumps(suspect_list),
                    json.dumps(bad_list),
                    json.dumps(pending_list),
                    json.dumps(bq_serial),
                    json.dumps(lq_serial),
                    json.dumps(tr_serial),
                    cur_conv_json,
                    log_seq,
                    all_cpp_passed,
                    ts,
                ),
            )

        if ckpt_path is not None:
            ckpt_obj = {
                'clean': clean_list,
                'suspect': sorted(suspect_list),
                'bad': bad_list,
                'log_seq': log_seq,
                'pending': sorted(pending_list),
                'cur_converted': sorted(cur_conv) if cur_conv is not None else [],
                'updated': ts,
            }
            atomic_write_text(Path(ckpt_path), json.dumps(ckpt_obj, indent=2))

    def delete(self, corpus: str) -> bool:
        """Delete persisted bisect state for *corpus*."""
        with self._s.tx():
            cur = self._s.conn.execute(
                'DELETE FROM bisect_state WHERE corpus = ?', (corpus,),
            )
            return cur.rowcount > 0


class _BenchRunsRepo:
    """Append-only corpus benchmark & performance history."""

    def __init__(self, store: 'Store'):
        self._s = store

    def _effective_seconds(self, row: dict[str, Any] | None) -> float | None:
        if not row:
            return None
        for key in ('case_sum_seconds', 'cpu_seconds', 'wall_seconds'):
            val = row.get(key)
            if val is not None and float(val) > 0.0:
                return float(val)
        return None

    def latest(
        self,
        corpus: str,
        *,
        stage: str | None = None,
        side: str | None = None,
    ) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT id, ts, corpus, stage, side, git_commit, workflow_id, '
            'run_id, unit_key, n_cpp_stems, n_total_stems, passed, failed, '
            'total, ok, cpu_seconds, wall_seconds, case_sum_seconds, '
            'origin_cpu_seconds, ratio, cases_json '
            'FROM bench_runs '
            'WHERE corpus = ? '
            '  AND (? IS NULL OR stage = ?) '
            '  AND (? IS NULL OR side = ?) '
            'ORDER BY id DESC LIMIT 1',
            (corpus, stage, stage, side, side),
        ).fetchone()
        if row is None:
            return None
        d = dict(row)
        d['ok'] = bool(d['ok'])
        d['cases'] = json.loads(d['cases_json']) if d['cases_json'] else {}
        return d

    def record(
        self,
        corpus: str,
        stage: str,
        side: str,
        *,
        ok: bool,
        git_commit: str = '',
        workflow_id: str = '',
        run_id: str = '',
        unit_key: str = '',
        n_cpp_stems: int = 0,
        n_total_stems: int = 0,
        passed: int = 0,
        failed: int = 0,
        total: int = 0,
        cpu_seconds: float | None = None,
        wall_seconds: float | None = None,
        case_sum_seconds: float | None = None,
        origin_cpu_seconds: float | None = None,
        ratio: float | None = None,
        cases: dict[str, float] | None = None,
        ts: str | None = None,
    ) -> int:
        stamp = ts or log.now_str()
        if origin_cpu_seconds is None and side != 'fortran':
            orig = self.latest(corpus, stage='origin', side='fortran')
            origin_cpu_seconds = self._effective_seconds(orig)
        if ratio is None and origin_cpu_seconds and origin_cpu_seconds > 0.0:
            cur_s = (
                case_sum_seconds
                if (case_sum_seconds is not None and case_sum_seconds > 0.0)
                else (
                    cpu_seconds
                    if (cpu_seconds is not None and cpu_seconds > 0.0)
                    else wall_seconds
                )
            )
            if cur_s is not None and cur_s > 0.0:
                ratio = round(float(cur_s) / float(origin_cpu_seconds), 4)
        cases_str = json.dumps(cases or {}, sort_keys=True)
        with self._s.tx():
            cur = self._s.conn.execute(
                'INSERT INTO bench_runs '
                '(ts, corpus, stage, side, git_commit, workflow_id, run_id, '
                ' unit_key, n_cpp_stems, n_total_stems, passed, failed, '
                ' total, ok, cpu_seconds, wall_seconds, case_sum_seconds, '
                ' origin_cpu_seconds, ratio, cases_json) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    stamp,
                    corpus,
                    stage,
                    side,
                    git_commit,
                    workflow_id,
                    run_id,
                    unit_key,
                    int(n_cpp_stems),
                    int(n_total_stems),
                    int(passed),
                    int(failed),
                    int(total),
                    1 if ok else 0,
                    cpu_seconds,
                    wall_seconds,
                    case_sum_seconds,
                    origin_cpu_seconds,
                    ratio,
                    cases_str,
                ),
            )
            return int(cur.lastrowid or 0)

    def query(
        self,
        *,
        corpus: str | None = None,
        stage: str | None = None,
        side: str | None = None,
        git_commit: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self._s.conn.execute(
            'SELECT id, ts, corpus, stage, side, git_commit, workflow_id, '
            'run_id, unit_key, n_cpp_stems, n_total_stems, passed, failed, '
            'total, ok, cpu_seconds, wall_seconds, case_sum_seconds, '
            'origin_cpu_seconds, ratio, cases_json '
            'FROM bench_runs '
            'WHERE (? IS NULL OR corpus = ?) '
            '  AND (? IS NULL OR stage = ?) '
            '  AND (? IS NULL OR side = ?) '
            '  AND (? IS NULL OR git_commit = ?) '
            'ORDER BY id DESC LIMIT ?',
            (
                corpus, corpus,
                stage, stage,
                side, side,
                git_commit, git_commit,
                int(limit),
            ),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['ok'] = bool(d['ok'])
            d['cases'] = json.loads(d['cases_json']) if d['cases_json'] else {}
            out.append(d)
        return out


class Store:
    """SQLite domain store with WAL mode and explicit short transactions."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = (Path(db_path).expanduser().resolve()
                        if db_path is not None else default_db_path())
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._tx_depth = 0
        self.conn = self._connect_and_init()

        self.meta = _MetaRepo(self)
        self.corpus = _CorpusRepo(self)
        self.stems = _StemsRepo(self)
        self.todo = _TodoRepo(self)
        self.units = _UnitsRepo(self)
        self.events = _EventsRepo(self)
        self.bisect = _BisectRepo(self)
        self.bench_runs = _BenchRunsRepo(self)

    def _connect_and_init(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,
        )
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout = 30000')
        conn.execute('PRAGMA foreign_keys = ON')

        # Concurrent first-open bootstrap: WAL switch and DDL can transiently
        # contend before the WAL file exists; retry briefly on lock errors.
        schema_sql = _SCHEMA_PATH.read_text(encoding='utf-8')
        deadline = time.monotonic() + 30.0
        while True:
            try:
                conn.execute('PRAGMA journal_mode = WAL')
                conn.execute('PRAGMA synchronous = NORMAL')
                # Fast path: skip DDL when all expected tables already exist.
                row = conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'meta'",
                ).fetchone()
                bisect_row = conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'bisect_state'",
                ).fetchone()
                bench_row = conn.execute(
                    "SELECT name FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'bench_runs'",
                ).fetchone()
                if row is None or bisect_row is None or bench_row is None:
                    conn.execute('BEGIN IMMEDIATE')
                    try:
                        for stmt in _split_sql(schema_sql):
                            conn.execute(stmt)
                        conn.execute(
                            'INSERT OR IGNORE INTO meta(key, value) '
                            'VALUES ("schema_version", ?)',
                            (str(SCHEMA_VERSION),),
                        )
                        conn.execute('COMMIT')
                    except BaseException:
                        conn.execute('ROLLBACK')
                        raise
                else:
                    ver = conn.execute(
                        'SELECT value FROM meta WHERE key = "schema_version"',
                    ).fetchone()
                    if ver is None:
                        conn.execute('BEGIN IMMEDIATE')
                        try:
                            conn.execute(
                                'INSERT OR IGNORE INTO meta(key, value) '
                                'VALUES ("schema_version", ?)',
                                (str(SCHEMA_VERSION),),
                            )
                            conn.execute('COMMIT')
                        except BaseException:
                            conn.execute('ROLLBACK')
                            raise
                break
            except sqlite3.OperationalError as exc:
                if 'locked' not in str(exc).lower() or time.monotonic() >= deadline:
                    conn.close()
                    raise
                time.sleep(0.02)
        return conn

    def close(self) -> None:
        if getattr(self, 'conn', None) is not None:
            self.conn.close()
            self.conn = None  # type: ignore[assignment]

    def __enter__(self) -> 'Store':
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @contextmanager
    def tx(self, *, readonly: bool = False):
        """Short transaction context manager (nested calls use SAVEPOINT)."""
        if self._tx_depth == 0:
            self.conn.execute('BEGIN' if readonly else 'BEGIN IMMEDIATE')
            self._tx_depth = 1
            try:
                yield self
                self.conn.execute('COMMIT')
            except BaseException:
                self.conn.execute('ROLLBACK')
                raise
            finally:
                self._tx_depth = 0
        else:
            sp = f'sp_{self._tx_depth}'
            self.conn.execute(f'SAVEPOINT {sp}')
            self._tx_depth += 1
            try:
                yield self
                self.conn.execute(f'RELEASE SAVEPOINT {sp}')
            except BaseException:
                self.conn.execute(f'ROLLBACK TO SAVEPOINT {sp}')
                self.conn.execute(f'RELEASE SAVEPOINT {sp}')
                raise
            finally:
                self._tx_depth -= 1

    # ── Import / Export / Check ───────────────────────────────
    def import_f2c_state(self, state_path: Path,
                         corpus: str | None = None) -> dict[str, str]:
        """Import an existing ``f2c_state.json`` into the store."""
        raw_obj = json.loads(state_path.read_text(encoding='utf-8'))
        raw_stems = raw_obj.get('stem_status', {})
        updated = str(raw_obj.get('updated', ''))
        normalized: dict[str, str] = {}
        for k, v in raw_stems.items():
            if k == BASELINE_KEY:
                continue
            normalized[k] = _LEGACY_STATE_ALIAS.get(v, v)
        name = corpus or corpus_name_for_state_path(state_path)
        self.stems.replace_all(
            name, normalized,
            updated=updated,
            target_dir=str(state_path.resolve().parent),
            preserve_fix_attempts=True,
        )
        return normalized

    def format_f2c_state(self, corpus: str) -> str:
        """Render ``f2c_state.json`` text from the store."""
        stem_status = self.stems.get_all(corpus)
        c_row = self.corpus.get(corpus)
        updated = (c_row['updated'] if c_row and c_row['updated']
                   else log.now_str())
        payload = {
            'stem_status': stem_status,
            'updated': updated,
        }
        return json.dumps(payload, indent=2) + '\n'

    def export_f2c_state(self, corpus: str, state_path: Path) -> None:
        """Atomically export a corpus's ``f2c_state.json``."""
        text = self.format_f2c_state(corpus)
        atomic_write_text(state_path, text)

    def import_todo(self, todo_path: Path) -> int:
        """Import an existing ``todo_v2.yml`` into the store."""
        from . import todo_v2
        entries = todo_v2.parse_file(todo_path)
        updated, generator = _parse_todo_header(todo_path)
        self.todo.replace_all(
            entries,
            updated=updated or log.now_str(),
            generator=generator or DEFAULT_TODO_GENERATOR,
        )
        return len(entries)

    def format_todo(self) -> str:
        """Render ``todo_v2.yml`` text from the store."""
        from . import todo_v2
        entries = self.todo.list_all()
        updated = self.meta.get('todo_updated') or log.now_str()
        generator = self.meta.get('todo_generator') or DEFAULT_TODO_GENERATOR
        return todo_v2.format_entries(
            entries, updated=updated, generator=generator,
        )

    def export_todo(self, todo_path: Path) -> None:
        """Atomically export ``todo_v2.yml``."""
        text = self.format_todo()
        atomic_write_text(todo_path, text)

    def check(self, *, todo_path: Path | None = None,
              state_paths: dict[str, Path] | None = None) -> list[str]:
        """Run integrity and export-consistency checks. Returns issue list."""
        issues: list[str] = []

        # 1. SQLite integrity check.
        ic_rows = self.conn.execute('PRAGMA integrity_check').fetchall()
        if len(ic_rows) != 1 or ic_rows[0][0] != 'ok':
            issues.append(f'sqlite integrity_check failed: {[r[0] for r in ic_rows]}')

        # 2. Foreign key check.
        fk_rows = self.conn.execute('PRAGMA foreign_key_check').fetchall()
        if fk_rows:
            issues.append(f'sqlite foreign_key_check found {len(fk_rows)} violation(s)')

        # 3. Schema version check.
        ver = self.meta.schema_version()
        if ver != SCHEMA_VERSION:
            issues.append(f'schema_version mismatch: db={ver}, expected={SCHEMA_VERSION}')

        # 4. Compare todo_v2.yml export if requested and present.
        if todo_path is not None and todo_path.exists():
            from . import todo_v2
            try:
                disk_entries = todo_v2.parse_file(todo_path)
            except todo_v2.TodoFormatError as exc:
                issues.append(f'todo_v2.yml parse error: {exc}')
            else:
                db_entries = self.todo.list_all()
                disk_dicts = [todo_v2._to_dict(e) for e in _sort_entries(disk_entries)]
                db_dicts = [todo_v2._to_dict(e) for e in _sort_entries(db_entries)]
                disk_status = [(e.id, getattr(e.status, 'value', str(e.status)))
                               for e in _sort_entries(disk_entries)]
                db_status = [(e.id, getattr(e.status, 'value', str(e.status)))
                             for e in _sort_entries(db_entries)]
                if disk_dicts != db_dicts or disk_status != db_status:
                    issues.append(
                        f'todo_v2.yml drift: disk={len(disk_entries)} entries, '
                        f'db={len(db_entries)} entries',
                    )

        # 5. Compare f2c_state.json files against DB corpora.
        checked_corpora: dict[str, Path] = {}
        if state_paths:
            checked_corpora.update(state_paths)
        else:
            for c in self.corpus.list_all():
                if c['target_dir']:
                    cand = Path(c['target_dir']) / 'f2c_state.json'
                    if cand.exists():
                        checked_corpora[c['name']] = cand
        for name, spath in sorted(checked_corpora.items()):
            if not spath.exists():
                issues.append(f'corpus {name}: state file missing: {spath}')
                continue
            try:
                raw = json.loads(spath.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError) as exc:
                issues.append(f'corpus {name}: invalid JSON in {spath}: {exc}')
                continue
            disk_stems = {
                k: _LEGACY_STATE_ALIAS.get(v, v)
                for k, v in raw.get('stem_status', {}).items()
                if k != BASELINE_KEY
            }
            db_stems = self.stems.get_all(name)
            if list(disk_stems.items()) != list(db_stems.items()):
                issues.append(
                    f'corpus {name}: f2c_state.json drift '
                    f'(disk={len(disk_stems)} stems, db={len(db_stems)} stems)',
                )

        return issues


def _split_sql(sql: str) -> list[str]:
    """Split a simple schema SQL script into executable statements."""
    lines = [ln for ln in sql.splitlines() if not ln.lstrip().startswith('--')]
    joined = '\n'.join(lines)
    return [stmt.strip() for stmt in joined.split(';') if stmt.strip()]


def _sort_entries(entries: list[Any]) -> list[Any]:
    rank = {'open': 0, 'done': 1, 'skip': 2}
    return sorted(
        entries,
        key=lambda e: (rank.get(getattr(e.status, 'value', str(e.status)), 9), e.id),
    )


def get_store(db_path: Path | str | None = None) -> Store:
    """Return a per-thread cached :class:`Store` for *db_path*.

    SQLite connections are thread-affine by default; keying by
    ``(pid, thread_id, path)`` allows multi-threaded Temporal workers
    (``ThreadPoolExecutor``) to share one process safely under WAL mode.
    """
    resolved = (Path(db_path).expanduser().resolve()
                if db_path is not None else default_db_path())
    key = (os.getpid(), threading.get_ident(), resolved)
    with _STORE_CACHE_LOCK:
        cached = _STORE_CACHE.get(key)
        if cached is not None and cached.conn is not None:
            if resolved.exists():
                return cached
            # DB file was deleted out from under us (e.g., --fresh or test cleanup).
            cached.close()
            _STORE_CACHE.pop(key, None)
        store = Store(resolved)
        _STORE_CACHE[key] = store
        return store


def close_cached_stores() -> None:
    """Close all cached Store connections."""
    with _STORE_CACHE_LOCK:
        for s in list(_STORE_CACHE.values()):
            with suppress(sqlite3.Error, OSError):
                s.close()
        _STORE_CACHE.clear()


atexit.register(close_cached_stores)
