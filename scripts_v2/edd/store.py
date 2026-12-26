"""SQLite domain store for ALForce harness state (P1).

Single global database at ``<repo>/.alforce/state.db`` (overridable via
``ALFORCE_DB_PATH`` or an explicit ``db_path`` argument).  Runs in WAL mode
with ``busy_timeout = 30000`` and ``foreign_keys = ON``.  Every mutating
operation executes inside a short ``BEGIN IMMEDIATE`` transaction so concurrent
processes serialize cleanly without ``SQLITE_BUSY`` upgrade failures.
"""

import atexit
import json
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from alcorpora.verify import log
from . import config

SCHEMA_VERSION = 5
DB_ENV_VAR = 'ALFORCE_DB_PATH'
DEFAULT_TODO_GENERATOR = 'scripts_v2/test.py run'
BASELINE_KEY = 'baseline/baseline'

ISSUE_CATEGORIES = frozenset({
    'compiler', 'runtime', 'perf', 'memory', 'harness', 'protocol',
})
ISSUE_SEVERITIES = frozenset({'critical', 'high', 'medium', 'low'})
ISSUE_ACTIVE_STATUSES = frozenset({'open', 'in_progress', 'reproduced'})
ISSUE_CLOSED_STATUSES = frozenset({'fixed', 'wontfix'})
ISSUE_STATUSES = ISSUE_ACTIVE_STATUSES | ISSUE_CLOSED_STATUSES

_SCHEMA_PATH = Path(__file__).resolve().parent / 'store_schema.sql'

# Process-local store cache keyed by (pid, resolved_db_path).
_STORE_CACHE: dict[tuple[int, int, Path], 'Store'] = {}
_STORE_CACHE_LOCK = threading.Lock()


def default_db_path() -> Path:
    """Resolve the default SQLite database path at call time."""
    return db_path_for_repo(config.PROJECT_ROOT)


def db_path_for_repo(root: Path) -> Path:
    """Use the specified checkout, including when it is a temporary repository."""
    env = os.environ.get(DB_ENV_VAR, '').strip()
    if env:
        return Path(env).expanduser().resolve()
    return (root / '.alforce' / 'state.db').resolve()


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
        sibling = (resolved.parent / '.alforce' / 'state.db').resolve()
        parent_db = (resolved.parent.parent / '.alforce' / 'state.db').resolve()
        if not sibling.is_file() and parent_db.is_file():
            return parent_db
        return sibling


def canonical_corpus_name(corpus: str) -> str:
    """Return canonical corpus name with whitespace and leading ``build_`` stripped."""
    name = str(corpus or '').strip()
    return name[6:] if name.startswith('build_') else name


def corpus_name_for_state_path(state_path: Path) -> str:
    """Derive a stable corpus identifier from an ``f2c_state.json`` path."""
    target = state_path.resolve().parent
    root = config.PROJECT_ROOT.resolve()
    if target.parent == root:
        return canonical_corpus_name(target.name)
    return str(target)


def resolve_corpus(corpus: str, config_path: str, *, fallback: str = 'default') -> str:
    """Resolve one corpus name before constructing any unit or Store key."""
    name = canonical_corpus_name(corpus)
    if name or not config_path:
        return name or fallback
    path = Path(config_path)
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        raw = {}
    target = raw.get('target_dir') if isinstance(raw, dict) else None
    if isinstance(target, str) and target:
        return corpus_name_for_state_path(Path(target) / 'f2c_state.json')
    return canonical_corpus_name(path.stem) or fallback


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
    return (st_info.st_mtime_ns, st_info.st_size)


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
        cname = canonical_corpus_name(name)
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, target_dir, updated) '
                'VALUES (?, ?, ?) '
                'ON CONFLICT(name) DO UPDATE SET '
                'target_dir = CASE WHEN excluded.target_dir != "" '
                'THEN excluded.target_dir ELSE corpus.target_dir END, '
                'updated = CASE WHEN excluded.updated != "" '
                'THEN excluded.updated ELSE corpus.updated END',
                (cname, target_dir, updated),
            )

    def get(self, name: str) -> dict[str, Any] | None:
        cname = canonical_corpus_name(name)
        row = self._s.conn.execute(
            'SELECT name, target_dir, origin_fingerprint, origin_ok, updated '
            'FROM corpus WHERE name = ?',
            (cname,),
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
        cname = canonical_corpus_name(name)
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, origin_fingerprint, origin_ok, updated) '
                'VALUES (?, ?, ?, ?) '
                'ON CONFLICT(name) DO UPDATE SET '
                'origin_fingerprint = excluded.origin_fingerprint, '
                'origin_ok = excluded.origin_ok, '
                'updated = excluded.updated',
                (cname, fingerprint, int(bool(ok)), ts),
            )

    def set_updated(self, name: str, updated: str) -> None:
        cname = canonical_corpus_name(name)
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO corpus(name, updated) VALUES (?, ?) '
                'ON CONFLICT(name) DO UPDATE SET updated = excluded.updated',
                (cname, updated),
            )

    def delete(self, name: str) -> None:
        cname = canonical_corpus_name(name)
        with self._s.tx():
            self._s.conn.execute('DELETE FROM corpus WHERE name = ?', (cname,))


class _StemsRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    def get_all(self, corpus: str) -> dict[str, str]:
        """Return ``{stem: status}`` in stored order, excluding virtual keys."""
        cname = canonical_corpus_name(corpus)
        rows = self._s.conn.execute(
            'SELECT stem, status FROM stems '
            'WHERE corpus = ? AND status != "" AND stem != ? '
            'ORDER BY sort_order, stem',
            (cname, BASELINE_KEY),
        ).fetchall()
        return {row['stem']: row['status'] for row in rows}

    def get(self, corpus: str, stem: str) -> dict[str, Any] | None:
        cname = canonical_corpus_name(corpus)
        row = self._s.conn.execute(
            'SELECT corpus, stem, status, fix_attempts, sort_order, updated '
            'FROM stems WHERE corpus = ? AND stem = ?',
            (cname, stem),
        ).fetchone()
        return dict(row) if row is not None else None

    def set_status(self, corpus: str, stem: str, status: str, *,
                   updated: str | None = None) -> None:
        cname = canonical_corpus_name(corpus)
        ts = log.now_str() if updated is None else updated
        val = getattr(status, 'value', str(status))
        with self._s.tx():
            self._s.corpus.ensure(cname, updated=ts)
            existing = self._s.conn.execute(
                'SELECT sort_order FROM stems WHERE corpus = ? AND stem = ?',
                (cname, stem),
            ).fetchone()
            if existing is not None:
                self._s.conn.execute(
                    'UPDATE stems SET status = ?, updated = ? '
                    'WHERE corpus = ? AND stem = ?',
                    (val, ts, cname, stem),
                )
            else:
                max_row = self._s.conn.execute(
                    'SELECT COALESCE(MAX(sort_order), -1) AS m '
                    'FROM stems WHERE corpus = ?',
                    (cname,),
                ).fetchone()
                next_order = int(max_row['m']) + 1
                self._s.conn.execute(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, ?, 0, ?, ?)',
                    (cname, stem, val, next_order, ts),
                )
            self._s.corpus.set_updated(cname, ts)

    def replace_all(self, corpus: str, stem_status: dict[str, str], *,
                    updated: str | None = None,
                    target_dir: str = '',
                    preserve_fix_attempts: bool = True) -> None:
        """Atomically replace a corpus's stem status table, preserving key order."""
        cname = canonical_corpus_name(corpus)
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.corpus.ensure(cname, target_dir=target_dir, updated=ts)
            prev_attempts: dict[str, int] = {}
            if preserve_fix_attempts:
                rows = self._s.conn.execute(
                    'SELECT stem, fix_attempts FROM stems '
                    'WHERE corpus = ? AND fix_attempts > 0',
                    (cname,),
                ).fetchall()
                prev_attempts = {r['stem']: int(r['fix_attempts']) for r in rows}

            # Keep virtual baseline fix_attempts row intact if present.
            self._s.conn.execute(
                'DELETE FROM stems WHERE corpus = ? AND stem != ?',
                (cname, BASELINE_KEY),
            )
            params = []
            for idx, (stem, status) in enumerate(stem_status.items()):
                if stem == BASELINE_KEY:
                    continue
                val = getattr(status, 'value', str(status))
                attempts = prev_attempts.get(stem, 0)
                params.append((cname, stem, val, attempts, idx, ts))
            if params:
                self._s.conn.executemany(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, ?, ?, ?, ?)',
                    params,
                )
            self._s.corpus.set_updated(cname, ts)

    def get_fix_attempts(self, corpus: str) -> dict[str, int]:
        cname = canonical_corpus_name(corpus)
        rows = self._s.conn.execute(
            'SELECT stem, fix_attempts FROM stems '
            'WHERE corpus = ? AND fix_attempts > 0',
            (cname,),
        ).fetchall()
        return {row['stem']: int(row['fix_attempts']) for row in rows}

    def get_fix_attempt(self, corpus: str, stem: str) -> int:
        cname = canonical_corpus_name(corpus)
        row = self._s.conn.execute(
            'SELECT fix_attempts FROM stems WHERE corpus = ? AND stem = ?',
            (cname, stem),
        ).fetchone()
        return int(row['fix_attempts']) if row is not None else 0

    def set_fix_attempt(self, corpus: str, stem: str, attempts: int) -> None:
        cname = canonical_corpus_name(corpus)
        ts = log.now_str()
        val = int(attempts)
        with self._s.tx():
            self._s.corpus.ensure(cname)
            existing = self._s.conn.execute(
                'SELECT 1 FROM stems WHERE corpus = ? AND stem = ?',
                (cname, stem),
            ).fetchone()
            if existing is not None:
                self._s.conn.execute(
                    'UPDATE stems SET fix_attempts = ?, updated = ? '
                    'WHERE corpus = ? AND stem = ?',
                    (val, ts, cname, stem),
                )
            else:
                # Virtual or not-yet-saved stem: status="" keeps it out of
                # f2c_state.json exports while persisting fix_attempts.
                self._s.conn.execute(
                    'INSERT INTO stems(corpus, stem, status, fix_attempts, '
                    'sort_order, updated) VALUES (?, ?, "", ?, -1, ?)',
                    (cname, stem, val, ts),
                )

    def bump_fix_attempt(self, corpus: str, stem: str) -> int:
        cname = canonical_corpus_name(corpus)
        with self._s.tx():
            cur = self.get_fix_attempt(cname, stem)
            nxt = cur + 1
            self.set_fix_attempt(cname, stem, nxt)
            return nxt

    def reset_fix_attempts(self, corpus: str) -> None:
        cname = canonical_corpus_name(corpus)
        with self._s.tx():
            self._s.conn.execute(
                'UPDATE stems SET fix_attempts = 0 WHERE corpus = ?',
                (cname,),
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
            corpus=str(row['corpus'] or ''),
            stage=str(row['stage'] or ''),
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
            canonical_corpus_name(getattr(entry, 'corpus', '') or ''),
            getattr(entry, 'stage', '') or '',
            updated,
        )

    def list_all(self) -> list[Any]:
        rows = self._s.conn.execute(
            'SELECT id, status, kind, stem, test, fail_type, configs_json, '
            'log_path, created, retries, body, corpus, stage FROM todo '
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
            'log_path, created, retries, body, corpus, stage FROM todo WHERE id = ?',
            (entry_id,),
        ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def next_open(self) -> Any | None:
        row = self._s.conn.execute(
            'SELECT id, status, kind, stem, test, fail_type, configs_json, '
            'log_path, created, retries, body, corpus, stage FROM todo '
            'WHERE status = "open" ORDER BY id LIMIT 1',
        ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def upsert(self, entry: Any, *, updated: str | None = None) -> None:
        ts = log.now_str() if updated is None else updated
        with self._s.tx():
            self._s.conn.execute(
                'INSERT INTO todo(id, status, kind, stem, test, fail_type, '
                'configs_json, log_path, created, retries, body, corpus, stage, updated) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) '
                'ON CONFLICT(id) DO UPDATE SET '
                'status = excluded.status, kind = excluded.kind, '
                'stem = excluded.stem, test = excluded.test, '
                'fail_type = excluded.fail_type, '
                'configs_json = excluded.configs_json, '
                'log_path = excluded.log_path, created = excluded.created, '
                'retries = excluded.retries, body = excluded.body, '
                'corpus = CASE WHEN excluded.corpus != "" THEN excluded.corpus ELSE todo.corpus END, '
                'stage = CASE WHEN excluded.stage != "" THEN excluded.stage ELSE todo.stage END, '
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
                'corpus, stage, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
                    'configs_json, log_path, created, retries, body, corpus, stage, updated) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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


def derive_unit_outcome(status: str, result: dict[str, Any] | None) -> str:
    """Derive explicit semantic outcome from unit terminal *status* and *result*."""
    if status == 'completed':
        data = result or {}
        for key in ('build_ok', 'bench_ok', 'passed', 'ok', 'marked_done'):
            if data.get(key) is False:
                return 'not_passed'
        stem_res = str(data.get('stem_result') or '').upper()
        if stem_res in ('BUILD_FAIL', 'DIFF', 'CRASHED', 'TIMEOUT', 'F2C_FAIL'):
            return 'not_passed'
        return 'ok'
    if status in ('failed', 'aborted', 'crashed', 'paused'):
        return status
    return ''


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
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, attempt, '
            'result_json, git_commit, agent_pgid, agent_started, started, '
            'finished FROM units WHERE unit_key = ? ORDER BY id DESC LIMIT 1',
            (unit_key,),
        ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def get_completed(self, unit_key: str) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, attempt, '
            'result_json, git_commit, agent_pgid, agent_started, started, '
            'finished FROM units WHERE unit_key = ? AND status = "completed" '
            'ORDER BY id DESC LIMIT 1',
            (unit_key,),
        ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    @staticmethod
    def _escape_like(text: str) -> str:
        return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')

    def max_fix_round(self, corpus: str, key: str) -> int:
        prefixes = (
            f'fix:begin:{corpus}:{key}:',
            f'fix:et_commit:{corpus}:{key}:',
            f'fix:et_exhausted:{corpus}:{key}:',
            f'fix:finalize:{corpus}:{key}:',
        )
        where = " OR ".join("unit_key LIKE ? ESCAPE '\\'" for _ in prefixes)
        params = tuple(f'{self._escape_like(p)}%' for p in prefixes)
        rows = self._s.conn.execute(
            f'SELECT unit_key FROM units WHERE {where}',
            params,
        ).fetchall()
        max_r = 0
        for row in rows:
            uk = str(row['unit_key'] or '')
            for p in prefixes:
                if uk.startswith(p):
                    suffix = uk[len(p):]
                    if suffix.isdigit():
                        max_r = max(max_r, int(suffix))
                    break
        return max_r

    def has_completed_tdd_commit(self, entry_id: str) -> bool:
        prefix = f'tdd:commit:{entry_id}:'
        rows = self._s.conn.execute(
            "SELECT result_json FROM units "
            "WHERE unit_key LIKE ? ESCAPE '\\' AND status = 'completed'",
            (f'{self._escape_like(prefix)}%',),
        ).fetchall()
        for row in rows:
            raw = row['result_json']
            if not raw:
                continue
            try:
                res = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if (
                isinstance(res, dict)
                and bool(res.get('committed'))
                and bool(res.get('marked_done'))
            ):
                return True
        return False

    def list_by_workflow(self, workflow_id: str,
                         run_id: str | None = None) -> list[dict[str, Any]]:
        if run_id is None:
            rows = self._s.conn.execute(
                'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
                'parent_unit_key, corpus, stage, kind, status, outcome, attempt, '
                'result_json, git_commit, agent_pgid, agent_started, started, '
                'finished FROM units WHERE workflow_id = ? ORDER BY id ASC',
                (workflow_id,),
            ).fetchall()
        else:
            rows = self._s.conn.execute(
                'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
                'parent_unit_key, corpus, stage, kind, status, outcome, attempt, '
                'result_json, git_commit, agent_pgid, agent_started, started, '
                'finished FROM units WHERE workflow_id = ? AND run_id = ? '
                'ORDER BY id ASC',
                (workflow_id, run_id),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def start(self, unit_key: str, *, workflow_id: str = '', run_id: str = '',
              parent_workflow_id: str = '', parent_unit_key: str = '',
              corpus: str = '', stage: str = '',
              kind: str = '', attempt: int = 1,
              agent_pgid: int | None = None, agent_started: str = '',
              started: str | None = None) -> int:
        ts = log.now_str() if started is None else started
        norm_corpus = canonical_corpus_name(corpus)
        with self._s.tx():
            cur = self._s.conn.execute(
                'INSERT INTO units(unit_key, workflow_id, run_id, '
                'parent_workflow_id, parent_unit_key, corpus, stage, kind, '
                'status, outcome, attempt, result_json, git_commit, agent_pgid, '
                'agent_started, started, finished) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, "running", "", ?, "{}", "", ?, ?, ?, "")',
                (unit_key, workflow_id, run_id, parent_workflow_id,
                 parent_unit_key, norm_corpus, stage, kind, int(attempt),
                 agent_pgid, agent_started, ts),
            )
            return int(cur.lastrowid or 0)

    def finish(self, unit_key: str, *, status: str = 'completed',
               outcome: str = '',
               result: dict[str, Any] | None = None,
               git_commit: str = '', finished: str | None = None,
               parent_workflow_id: str = '', parent_unit_key: str = '',
               corpus: str = '', stage: str = '',
               workflow_id: str = '', run_id: str = '',
               exec_id: int | None = None) -> None:
        ts = log.now_str() if finished is None else finished
        res_json = json.dumps(result if result is not None else {})
        norm_corpus = canonical_corpus_name(corpus)
        eff_outcome = outcome or derive_unit_outcome(status, result)
        with self._s.tx():
            target_id = exec_id
            if target_id is None:
                row = self._s.conn.execute(
                    'SELECT id FROM units WHERE unit_key = ? ORDER BY id DESC LIMIT 1',
                    (unit_key,),
                ).fetchone()
                if row is not None:
                    target_id = int(row['id'])
            if target_id is not None:
                self._s.conn.execute(
                    'UPDATE units SET '
                    'parent_workflow_id = CASE WHEN ? != "" THEN ? ELSE parent_workflow_id END, '
                    'parent_unit_key = CASE WHEN ? != "" THEN ? ELSE parent_unit_key END, '
                    'corpus = CASE WHEN ? != "" THEN ? ELSE corpus END, '
                    'stage = CASE WHEN ? != "" THEN ? ELSE stage END, '
                    'status = ?, '
                    'outcome = ?, '
                    'result_json = ?, '
                    'git_commit = CASE WHEN ? != "" THEN ? ELSE git_commit END, '
                    'agent_pgid = NULL, '
                    'finished = ? '
                    'WHERE id = ?',
                    (
                        parent_workflow_id, parent_workflow_id,
                        parent_unit_key, parent_unit_key,
                        norm_corpus, norm_corpus,
                        stage, stage,
                        status, eff_outcome, res_json,
                        git_commit, git_commit,
                        ts, target_id,
                    ),
                )
            else:
                self._s.conn.execute(
                    'INSERT INTO units(unit_key, workflow_id, run_id, '
                    'parent_workflow_id, parent_unit_key, corpus, stage, status, '
                    'outcome, result_json, git_commit, agent_pgid, finished) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)',
                    (unit_key, workflow_id, run_id, parent_workflow_id,
                     parent_unit_key, norm_corpus, stage, status, eff_outcome,
                     res_json, git_commit, ts),
                )

    def set_agent_pgid(self, unit_key: str, pgid: int | None,
                       agent_started: str | None = None,
                       *, exec_id: int | None = None) -> None:
        started = log.now_str() if (agent_started is None and pgid is not None) else (agent_started or '')
        with self._s.tx():
            target_id = exec_id
            if target_id is None:
                row = self._s.conn.execute(
                    'SELECT id FROM units WHERE unit_key = ? ORDER BY id DESC LIMIT 1',
                    (unit_key,),
                ).fetchone()
                if row is None:
                    return
                target_id = int(row['id'])
            self._s.conn.execute(
                'UPDATE units SET agent_pgid = ?, agent_started = ? '
                'WHERE id = ?',
                (pgid, started, target_id),
            )

    def running_with_pgid(self) -> list[dict[str, Any]]:
        rows = self._s.conn.execute(
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, attempt, '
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
        cname = canonical_corpus_name(corpus)
        row = self._s.conn.execute(
            'SELECT corpus, clean_json, suspect_json, bad_json, pending_json, '
            'batch_queue_json, layer_queue_json, timeout_retried_json, '
            'cur_converted_json, bisect_log_seq, all_cpp_probe_passed, updated '
            'FROM bisect_state WHERE corpus = ?',
            (cname,),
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
        batch_meta: list[dict[str, Any]] = [
            (
                dict(item[3])
                if len(item) >= 4 and isinstance(item[3], dict)
                else {}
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
            'batch_meta': batch_meta,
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
        updated: str | None = None,
    ) -> None:
        """Persist bisect state atomically into ``bisect_state``."""
        ts = log.now_str() if updated is None else updated
        clean_list = sorted(state_dict.get('clean') or ())
        suspect_list = list(state_dict.get('suspect') or ())
        bad_list = sorted(state_dict.get('bad') or ())
        pending_list = list(state_dict.get('pending') or ())

        bq_items = list(state_dict.get('batch_queue') or ())
        bm_raw = list(state_dict.get('batch_meta') or ())
        bq_serial: list[list[Any]] = []
        for idx, (b, lvl, parent) in enumerate(bq_items):
            entry: list[Any] = [list(b), int(lvl), (None if parent is None else int(parent))]
            meta = bm_raw[idx] if idx < len(bm_raw) and isinstance(bm_raw[idx], dict) else {}
            if meta:
                entry.append(dict(meta))
            bq_serial.append(entry)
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

        cname = canonical_corpus_name(corpus)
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
                    cname,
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

    def delete(self, corpus: str) -> bool:
        """Delete persisted bisect state for *corpus*."""
        cname = canonical_corpus_name(corpus)
        with self._s.tx():
            cur = self._s.conn.execute(
                'DELETE FROM bisect_state WHERE corpus = ?', (cname,),
            )
            return cur.rowcount > 0


class _BenchRunsRepo:
    """Append-only corpus benchmark & performance history."""

    def __init__(self, store: 'Store'):
        self._s = store

    @staticmethod
    def _matched_seconds(
        *,
        cases: dict[str, float] | None,
        case_sum_seconds: float | None,
        cpu_seconds: float | None,
        orig: dict[str, Any] | None,
    ) -> tuple[float, float] | None:
        """Return ``(current, origin)`` seconds measured on the SAME quantity, or None.

        A ratio is only meaningful when numerator and denominator are the same
        measurement of the same workload:

        * per-case sums, and only when both sides ran exactly the same cases;
        * else the suite-reported total CPU time on both sides.

        Wall-clock is never used: the origin row's wall time is the cost of
        preparing the reference (often a directory check), not of running the
        suite, and dividing a CPU or per-case total by it produced ratios of
        138x for MYSTRAN.
        """
        if not orig:
            return None
        o_cases = orig.get('cases') or {}
        if cases and o_cases and set(cases) == set(o_cases):
            o_sum = orig.get('case_sum_seconds')
            if o_sum is None:
                o_sum = sum(float(v) for v in o_cases.values())
            c_sum = case_sum_seconds
            if c_sum is None:
                c_sum = sum(float(v) for v in cases.values())
            if float(o_sum) > 0.0 and float(c_sum) > 0.0:
                return float(c_sum), float(o_sum)
        o_cpu = orig.get('cpu_seconds')
        if (
            cpu_seconds is not None
            and float(cpu_seconds) > 0.0
            and o_cpu is not None
            and float(o_cpu) > 0.0
        ):
            return float(cpu_seconds), float(o_cpu)
        return None

    def latest(
        self,
        corpus: str,
        *,
        stage: str | None = None,
        side: str | None = None,
    ) -> dict[str, Any] | None:
        cname = canonical_corpus_name(corpus)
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
            (cname, stage, stage, side, side),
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
        cname = canonical_corpus_name(corpus)
        stamp = ts or log.now_str()
        if side != 'fortran' and ok and origin_cpu_seconds is None and ratio is None:
            orig = self.latest(cname, stage='origin', side='fortran')
            matched = self._matched_seconds(
                cases=cases,
                case_sum_seconds=case_sum_seconds,
                cpu_seconds=cpu_seconds,
                orig=orig,
            )
            if matched is not None:
                cur_s, origin_cpu_seconds = matched
                ratio = round(cur_s / origin_cpu_seconds, 4)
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
                    cname,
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
        cname = canonical_corpus_name(corpus) if corpus is not None else None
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
                cname, cname,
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


class _AlertsRepo:
    def __init__(self, store: 'Store'):
        self._s = store

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_ev = d.pop('evidence_json', '{}')
        try:
            parsed = json.loads(raw_ev) if raw_ev else {}
            d['evidence'] = parsed if isinstance(parsed, dict) else {'value': parsed}
        except json.JSONDecodeError:
            d['evidence'] = {}
        return d

    def get(self, alert_id: int) -> dict[str, Any] | None:
        row = self._s.conn.execute(
            'SELECT * FROM alerts WHERE id = ?',
            (int(alert_id),),
        ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def upsert_open(
        self,
        *,
        dedupe_key: str,
        severity: str,
        kind: str,
        summary: str,
        corpus: str = '',
        workflow_id: str = '',
        run_id: str = '',
        unit_key: str = '',
        evidence: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> dict[str, Any]:
        stamp = ts or log.now_str()
        cname = canonical_corpus_name(corpus) if corpus else ''
        ev_str = json.dumps(evidence or {}, ensure_ascii=False, sort_keys=True)
        with self._s.tx():
            existing = self._s.conn.execute(
                "SELECT id FROM alerts WHERE dedupe_key = ? AND status IN ('open', 'acked') "
                'ORDER BY id DESC LIMIT 1',
                (dedupe_key,),
            ).fetchone()
            if existing is not None:
                aid = int(existing['id'])
                self._s.conn.execute(
                    'UPDATE alerts SET severity = ?, kind = ?, corpus = ?, workflow_id = ?, '
                    'run_id = ?, unit_key = ?, summary = ?, evidence_json = ?, '
                    'occurrences = occurrences + 1, updated_at = ? WHERE id = ?',
                    (
                        severity, kind, cname, workflow_id, run_id,
                        unit_key, summary, ev_str, stamp, aid,
                    ),
                )
                row = self._s.conn.execute(
                    'SELECT * FROM alerts WHERE id = ?', (aid,),
                ).fetchone()
                out = self._row_to_dict(row)
                out['is_new'] = False
                return out

            cur = self._s.conn.execute(
                'INSERT INTO alerts ('
                'dedupe_key, severity, kind, corpus, workflow_id, run_id, unit_key, '
                'status, summary, evidence_json, occurrences, created_at, updated_at'
                ") VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, 1, ?, ?)",
                (
                    dedupe_key, severity, kind, cname, workflow_id, run_id,
                    unit_key, summary, ev_str, stamp, stamp,
                ),
            )
            aid = int(cur.lastrowid or 0)
            row = self._s.conn.execute(
                'SELECT * FROM alerts WHERE id = ?', (aid,),
            ).fetchone()
            out = self._row_to_dict(row)
            out['is_new'] = True
            return out

    def has_resolved(self, dedupe_key: str) -> bool:
        """Return True when a resolved alert with *dedupe_key* already exists."""
        row = self._s.conn.execute(
            "SELECT 1 FROM alerts WHERE dedupe_key = ? AND status = 'resolved' LIMIT 1",
            (dedupe_key,),
        ).fetchone()
        return row is not None

    def resolve_absent_kinds(
        self,
        active_keys: set[str],
        *,
        auto_resolve_kinds: set[str] | frozenset[str],
        resolution: str = 'condition cleared',
        ts: str | None = None,
    ) -> int:
        if not auto_resolve_kinds:
            return 0
        stamp = ts or log.now_str()
        resolved_count = 0
        with self._s.tx():
            rows = self._s.conn.execute(
                "SELECT id, dedupe_key, kind FROM alerts WHERE status IN ('open', 'acked')"
            ).fetchall()
            for r in rows:
                if str(r['kind']) in auto_resolve_kinds and str(r['dedupe_key']) not in active_keys:
                    self._s.conn.execute(
                        "UPDATE alerts SET status = 'resolved', resolved_at = ?, "
                        'updated_at = ?, resolution = ? WHERE id = ?',
                        (stamp, stamp, resolution, int(r['id'])),
                    )
                    resolved_count += 1
        return resolved_count

    def list(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        corpus: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status == 'active':
            clauses.append("status IN ('open', 'acked')")
        elif status is not None and status != 'all':
            clauses.append('status = ?')
            params.append(status)
        if severity is not None:
            clauses.append('severity = ?')
            params.append(severity)
        if corpus is not None:
            clauses.append('corpus = ?')
            params.append(canonical_corpus_name(corpus))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ''
        params.append(int(limit))
        rows = self._s.conn.execute(
            f'SELECT * FROM alerts {where_sql} ORDER BY id DESC LIMIT ?',
            params,
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def ack(
        self,
        alert_id: int,
        *,
        note: str = '',
        ts: str | None = None,
    ) -> dict[str, Any] | None:
        stamp = ts or log.now_str()
        with self._s.tx():
            row = self._s.conn.execute(
                'SELECT * FROM alerts WHERE id = ?',
                (int(alert_id),),
            ).fetchone()
            if row is None:
                return None
            if row['status'] == 'resolved':
                return self._row_to_dict(row)
            d = self._row_to_dict(row)
            ev = dict(d['evidence'])
            if note:
                ev['ack_note'] = note
            acked_at = str(row['acked_at'] or '') or stamp
            self._s.conn.execute(
                "UPDATE alerts SET status = 'acked', acked_at = ?, updated_at = ?, "
                'evidence_json = ? WHERE id = ?',
                (
                    acked_at,
                    stamp,
                    json.dumps(ev, ensure_ascii=False, sort_keys=True),
                    int(alert_id),
                ),
            )
            updated = self._s.conn.execute(
                'SELECT * FROM alerts WHERE id = ?',
                (int(alert_id),),
            ).fetchone()
            return self._row_to_dict(updated) if updated is not None else None

    def resolve(
        self,
        alert_id: int,
        *,
        resolution: str = '',
        ts: str | None = None,
    ) -> dict[str, Any] | None:
        stamp = ts or log.now_str()
        with self._s.tx():
            row = self._s.conn.execute(
                'SELECT * FROM alerts WHERE id = ?',
                (int(alert_id),),
            ).fetchone()
            if row is None:
                return None
            if row['status'] == 'resolved' and not resolution:
                return self._row_to_dict(row)
            eff_res = resolution or str(row['resolution'] or '')
            resolved_at = str(row['resolved_at'] or '') or stamp
            self._s.conn.execute(
                "UPDATE alerts SET status = 'resolved', resolved_at = ?, "
                'updated_at = ?, resolution = ? WHERE id = ?',
                (resolved_at, stamp, eff_res, int(alert_id)),
            )
            updated = self._s.conn.execute(
                'SELECT * FROM alerts WHERE id = ?',
                (int(alert_id),),
            ).fetchone()
            return self._row_to_dict(updated) if updated is not None else None


class _PerfProfilesRepo:
    """Append-only archive of paired Fortran/C++ corpus performance profiles.

    Rows are written by ``scripts_v2/corpus_perf.py``.  Invalid runs are kept
    (with their reason and NULL ratios): the archive must show that a
    measurement was attempted and why it could not be trusted.

    The table is created on first use as well as by ``store_schema.sql``, so
    an existing database gains it without a schema-version bump — a bump would
    make every checkout that has not merged this table report a version
    mismatch from ``db check``.
    """

    _JSON_COLUMNS = (
        'env_json', 'hygiene_warnings_json', 'cases_json', 'top_slow_json',
        'perf_stat_json', 'hotspots_json', 'convert_json', 'runs_raw_json',
    )
    _MIGRATED_COLUMNS: tuple[tuple[str, str], ...] = (
        ('convert_ok', 'INTEGER'),
        ('convert_files_total', 'INTEGER'),
        ('convert_files_ok', 'INTEGER'),
        ('convert_files_err', 'INTEGER'),
        ('convert_wall_s', 'REAL'),
        ('convert_user_s', 'REAL'),
        ('convert_sys_s', 'REAL'),
        ('convert_sys_pct', 'REAL'),
        ('convert_cpu_util', 'REAL'),
        ('convert_effective_cores', 'REAL'),
        ('convert_parallel_efficiency', 'REAL'),
        ('convert_peak_procs', 'INTEGER'),
        ('convert_avg_procs', 'REAL'),
        ('convert_peak_rss_kb', 'INTEGER'),
        ('convert_peak_tree_pss_kb', 'INTEGER'),
        ('convert_avg_tree_pss_kb', 'INTEGER'),
        ('convert_peak_tree_rss_kb', 'INTEGER'),
        ('convert_pss_per_kloc_kb', 'REAL'),
        ('convert_minflt', 'INTEGER'),
        ('convert_majflt', 'INTEGER'),
        ('convert_nvcsw', 'INTEGER'),
        ('convert_nivcsw', 'INTEGER'),
        ('convert_loc_per_sec', 'REAL'),
        ('loc_expansion_ratio', 'REAL'),
        ('convert_hir_entities', 'INTEGER'),
        ('convert_hir_nodes', 'INTEGER'),
        ('convert_hir_storage', 'INTEGER'),
        ('convert_json', "TEXT NOT NULL DEFAULT '{}'"),
    )

    def __init__(self, store: 'Store'):
        self._s = store
        self._ready = False

    def _ensure_table(self) -> None:
        if self._ready:
            return
        for stmt in _split_sql(_SCHEMA_PATH.read_text(encoding='utf-8')):
            if 'perf_profiles' in stmt:
                self._s.conn.execute(stmt)
        existing = {
            row[1]
            for row in self._s.conn.execute('PRAGMA table_info(perf_profiles)').fetchall()
        }
        for col, col_def in self._MIGRATED_COLUMNS:
            if col not in existing:
                self._s.conn.execute(f'ALTER TABLE perf_profiles ADD COLUMN {col} {col_def}')
        self._ready = True

    @staticmethod
    def _flatten(
        profile_tier: str, summary: dict[str, Any], meta: dict[str, Any],
    ) -> dict[str, Any]:
        valid = bool(summary.get('valid'))
        res = (summary.get('resources') or {}) if valid else {}
        f_res, c_res = res.get('fortran') or {}, res.get('cpp') or {}
        perf = (summary.get('perf_stat') or {}) if valid else {}
        f_cpu = (summary.get('fortran_cpu') or {}) if valid else {}
        c_cpu = (summary.get('cpp_cpu') or {}) if valid else {}
        binfo = meta.get('binaries') or {}
        conv = meta.get('convert') or {}
        env = meta.get('env') or {}
        fort_loc = conv.get('fort_loc') if conv.get('fort_loc') is not None else binfo.get('fort_loc')
        cpp_loc = conv.get('cpp_loc') if conv.get('cpp_loc') is not None else binfo.get('cpp_loc')
        loc_ratio = conv.get('loc_expansion_ratio')
        if loc_ratio is None and fort_loc and cpp_loc:
            loc_ratio = float(cpp_loc) / float(fort_loc)
        row: dict[str, Any] = {
            'mode': str(meta.get('mode') or ''),
            'profile_tier': profile_tier,
            'git_commit': str(env.get('git_commit') or ''),
            'git_branch': str(env.get('git_branch') or ''),
            'git_dirty': 1 if env.get('git_dirty') else 0,
            'valid': 1 if valid else 0,
            'invalid_reason': '' if valid else str(summary.get('invalid_reason') or ''),
            'parity_ok': 0 if meta.get('parity_problems') else 1,
            'fflags': str(meta.get('fflags') or ''),
            'cxxflags': str(meta.get('cxxflags') or ''),
            'flags_hash': str(meta.get('flags_hash') or ''),
            'omp_threads': meta.get('omp_threads'),
            'cpu_pin': str(meta.get('cpu_pin') or ''),
            'warmup': meta.get('warmup'),
            'pairs': meta.get('pairs'),
            'n_cases': summary.get('n_cases') if valid else None,
            'n_effective_cases': summary.get('n_effective_cases') if valid else None,
            'n_short_cases': summary.get('n_short_cases') if valid else None,
            'fort_cpu_median_s': f_cpu.get('median'),
            'cpp_cpu_median_s': c_cpu.get('median'),
            'cpu_ratio': summary.get('weighted_cpu_ratio') if valid else None,
            'fort_wall_median_s': f_res.get('wall_median'),
            'cpp_wall_median_s': c_res.get('wall_median'),
            'wall_ratio': res.get('wall_ratio'),
            'fort_user_median_s': f_res.get('user_median'),
            'cpp_user_median_s': c_res.get('user_median'),
            'fort_sys_median_s': f_res.get('sys_median'),
            'cpp_sys_median_s': c_res.get('sys_median'),
            'fort_cpu_util': f_res.get('cpu_util'),
            'cpp_cpu_util': c_res.get('cpu_util'),
            'non_overlapping': (1 if summary.get('non_overlapping') else 0) if valid else None,
            'within_noise': (1 if summary.get('within_noise') else 0) if valid else None,
            'geomean_ratio': summary.get('geomean_ratio') if valid else None,
            'p50_ratio': summary.get('p50_ratio') if valid else None,
            'p90_ratio': summary.get('p90_ratio') if valid else None,
            'max_ratio': summary.get('max_ratio') if valid else None,
            'fort_peak_rss_kb': f_res.get('peak_rss_kb'),
            'cpp_peak_rss_kb': c_res.get('peak_rss_kb'),
            'peak_rss_ratio': summary.get('peak_rss_ratio') if valid else None,
            'fort_minflt': f_res.get('minflt'),
            'cpp_minflt': c_res.get('minflt'),
            'fort_majflt': f_res.get('majflt'),
            'cpp_majflt': c_res.get('majflt'),
            'fort_nvcsw': f_res.get('nvcsw'),
            'cpp_nvcsw': c_res.get('nvcsw'),
            'fort_nivcsw': f_res.get('nivcsw'),
            'cpp_nivcsw': c_res.get('nivcsw'),
            'fort_binary_bytes': binfo.get('fort_binary_bytes'),
            'cpp_binary_bytes': binfo.get('cpp_binary_bytes'),
            'binary_size_ratio': binfo.get('binary_size_ratio'),
            'fort_binary_sha256': str(binfo.get('fort_binary_sha256') or ''),
            'cpp_binary_sha256': str(binfo.get('cpp_binary_sha256') or ''),
            'fort_loc': fort_loc,
            'cpp_loc': cpp_loc,
            'convert_ok': (1 if conv.get('ok') else 0) if conv.get('ok') is not None else None,
            'convert_files_total': conv.get('files_total'),
            'convert_files_ok': conv.get('files_ok'),
            'convert_files_err': conv.get('files_err'),
            'convert_wall_s': conv.get('wall_seconds'),
            'convert_user_s': conv.get('user_seconds'),
            'convert_sys_s': conv.get('sys_seconds'),
            'convert_sys_pct': conv.get('sys_pct'),
            'convert_cpu_util': conv.get('cpu_util'),
            'convert_effective_cores': conv.get('effective_cores'),
            'convert_parallel_efficiency': conv.get('parallel_efficiency'),
            'convert_peak_procs': conv.get('peak_procs'),
            'convert_avg_procs': conv.get('avg_procs'),
            'convert_peak_rss_kb': conv.get('peak_rss_kb'),
            'convert_peak_tree_pss_kb': conv.get('peak_tree_pss_kb'),
            'convert_avg_tree_pss_kb': conv.get('avg_tree_pss_kb'),
            'convert_peak_tree_rss_kb': conv.get('peak_tree_rss_kb'),
            'convert_pss_per_kloc_kb': conv.get('pss_per_kloc_kb'),
            'convert_minflt': (conv.get('rusage') or {}).get('minflt'),
            'convert_majflt': (conv.get('rusage') or {}).get('majflt'),
            'convert_nvcsw': (conv.get('rusage') or {}).get('nvcsw'),
            'convert_nivcsw': (conv.get('rusage') or {}).get('nivcsw'),
            'convert_loc_per_sec': conv.get('loc_per_sec'),
            'loc_expansion_ratio': loc_ratio,
            'convert_hir_entities': conv.get('hir_entities'),
            'convert_hir_nodes': conv.get('hir_nodes'),
            'convert_hir_storage': conv.get('hir_storage'),
            'instructions_ratio': perf.get('instructions_ratio'),
            'cycles_ratio': perf.get('cycles_ratio'),
            'ipc_fortran': perf.get('ipc_fortran'),
            'ipc_cpp': perf.get('ipc_cpp'),
            'branch_miss_ratio': perf.get('branch_miss_ratio'),
            'cache_miss_ratio': perf.get('cache_miss_ratio'),
            'l1d_miss_ratio': perf.get('l1d_miss_ratio'),
            'dtlb_miss_ratio': perf.get('dtlb_miss_ratio'),
            'frontend_stall_ratio': perf.get('frontend_stall_ratio'),
        }
        payloads = {
            'env_json': env,
            'hygiene_warnings_json': summary.get('hygiene_warnings') or [],
            'cases_json': summary.get('cases_table') or [],
            'top_slow_json': summary.get('top_slow_cases') or [],
            'perf_stat_json': perf,
            'hotspots_json': meta.get('hotspots') or {},
            'convert_json': {k: v for k, v in conv.items() if k != 'timeline'},
            'runs_raw_json': meta.get('runs') or {},
        }
        for key, value in payloads.items():
            row[key] = json.dumps(value, sort_keys=True)
        return row

    def record(
        self,
        corpus: str,
        mode: str,
        profile_tier: str,
        *,
        summary: dict[str, Any],
        meta: dict[str, Any],
        artifact_dir: str = '',
        ts: str | None = None,
    ) -> int:
        if profile_tier not in ('simple', 'detailed'):
            raise ValueError(f'profile_tier must be simple or detailed, got {profile_tier!r}')
        row = self._flatten(profile_tier, summary, {**meta, 'mode': mode})
        row.update({
            'ts': ts or log.now_str(),
            'corpus': canonical_corpus_name(corpus),
            'artifact_dir': artifact_dir,
        })
        cols = sorted(row)
        with self._s.tx():
            self._ensure_table()
            cur = self._s.conn.execute(
                f"INSERT INTO perf_profiles ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [row[c] for c in cols],
            )
            return int(cur.lastrowid or 0)

    def _decode(self, row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for key in self._JSON_COLUMNS:
            out[key[:-5]] = json.loads(out[key]) if out.get(key) else None
        for key in ('valid', 'parity_ok', 'git_dirty'):
            out[key] = bool(out[key])
        return out

    def query(
        self,
        *,
        corpus: str | None = None,
        profile_tier: str | None = None,
        git_commit: str | None = None,
        valid_only: bool = False,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._s.tx():
            self._ensure_table()
            rows = self._s.conn.execute(
                'SELECT * FROM perf_profiles '
                'WHERE (? IS NULL OR corpus = ?) '
                '  AND (? IS NULL OR profile_tier = ?) '
                '  AND (? IS NULL OR git_commit = ?) '
                '  AND (? = 0 OR valid = 1) '
                'ORDER BY id DESC LIMIT ?',
                (
                    canonical_corpus_name(corpus) if corpus else None,
                    canonical_corpus_name(corpus) if corpus else None,
                    profile_tier, profile_tier, git_commit, git_commit,
                    1 if valid_only else 0, int(limit),
                ),
            ).fetchall()
        return [self._decode(r) for r in rows]

    def latest(
        self, corpus: str, *, profile_tier: str | None = None, valid_only: bool = False,
    ) -> dict[str, Any] | None:
        rows = self.query(
            corpus=corpus, profile_tier=profile_tier, valid_only=valid_only, limit=1)
        return rows[0] if rows else None


class _IssuesRepo:
    """Parallel issue tracker stored in ``state.db`` alongside ``todo``.

    Unlike ``todo``, rows here are NOT auto-drained by ``TddWorkflow`` or
    ``EddWorkflow`` and do NOT block workflow completion gates.  The table is
    created on first use (matching ``_PerfProfilesRepo``) so existing
    databases gain it without a ``SCHEMA_VERSION`` bump.
    """

    def __init__(self, store: 'Store'):
        self._s = store
        self._ready = False

    def _ensure_table(self) -> None:
        if self._ready:
            return
        for stmt in _split_sql(_SCHEMA_PATH.read_text(encoding='utf-8')):
            if ' issues ' in stmt or 'idx_issues_' in stmt:
                self._s.conn.execute(stmt)
        self._ready = True

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_ev = d.pop('evidence_json', '{}')
        try:
            parsed = json.loads(raw_ev) if raw_ev else {}
            d['evidence'] = parsed if isinstance(parsed, dict) else {'value': parsed}
        except json.JSONDecodeError:
            d['evidence'] = {}
        return d

    @staticmethod
    def _validate(
        *,
        category: str | None = None,
        severity: str | None = None,
        status: str | None = None,
    ) -> None:
        if category is not None and category not in ISSUE_CATEGORIES:
            raise ValueError(
                f'invalid issue category {category!r}; expected one of '
                f'{sorted(ISSUE_CATEGORIES)}'
            )
        if severity is not None and severity not in ISSUE_SEVERITIES:
            raise ValueError(
                f'invalid issue severity {severity!r}; expected one of '
                f'{sorted(ISSUE_SEVERITIES)}'
            )
        if status is not None and status not in ISSUE_STATUSES:
            raise ValueError(
                f'invalid issue status {status!r}; expected one of '
                f'{sorted(ISSUE_STATUSES)}'
            )

    def create(
        self,
        *,
        title: str,
        category: str,
        severity: str = 'medium',
        status: str = 'open',
        corpus: str = '',
        metric: str = '',
        evidence: dict[str, Any] | None = None,
        repro_case: str = '',
        dedupe_key: str = '',
        fix_commit: str = '',
        resolution: str = '',
        ts: str | None = None,
    ) -> dict[str, Any]:
        clean_title = str(title or '').strip()
        if not clean_title:
            raise ValueError('issue title must be non-empty')
        self._validate(category=category, severity=severity, status=status)
        stamp = ts or log.now_str()
        cname = canonical_corpus_name(corpus) if corpus else ''
        dkey = str(dedupe_key or '').strip()
        ev_dict = dict(evidence or {})
        closed_at = stamp if status in ISSUE_CLOSED_STATUSES else ''

        with self._s.tx():
            self._ensure_table()
            if dkey:
                existing = self._s.conn.execute(
                    'SELECT * FROM issues WHERE dedupe_key = ? '
                    "AND status IN ('open', 'in_progress', 'reproduced') "
                    'ORDER BY id DESC LIMIT 1',
                    (dkey,),
                ).fetchone()
                if existing is not None:
                    iid = int(existing['id'])
                    cur_dict = self._row_to_dict(existing)
                    merged_ev = dict(cur_dict['evidence'])
                    merged_ev.update(ev_dict)
                    self._s.conn.execute(
                        'UPDATE issues SET title = ?, category = ?, severity = ?, '
                        'corpus = ?, metric = ?, evidence_json = ?, repro_case = ?, '
                        'updated_at = ? WHERE id = ?',
                        (
                            clean_title,
                            category,
                            severity,
                            cname or str(existing['corpus'] or ''),
                            metric if metric else str(existing['metric'] or ''),
                            json.dumps(merged_ev, ensure_ascii=False, sort_keys=True),
                            repro_case if repro_case else str(existing['repro_case'] or ''),
                            stamp,
                            iid,
                        ),
                    )
                    row = self._s.conn.execute(
                        'SELECT * FROM issues WHERE id = ?', (iid,),
                    ).fetchone()
                    out = self._row_to_dict(row)
                    out['is_new'] = False
                    return out

            cur = self._s.conn.execute(
                'INSERT INTO issues ('
                'dedupe_key, title, category, severity, status, corpus, metric, '
                'evidence_json, repro_case, fix_commit, resolution, '
                'created_at, updated_at, closed_at'
                ') VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    dkey,
                    clean_title,
                    category,
                    severity,
                    status,
                    cname,
                    str(metric or ''),
                    json.dumps(ev_dict, ensure_ascii=False, sort_keys=True),
                    str(repro_case or ''),
                    str(fix_commit or ''),
                    str(resolution or ''),
                    stamp,
                    stamp,
                    closed_at,
                ),
            )
            iid = int(cur.lastrowid or 0)
            row = self._s.conn.execute(
                'SELECT * FROM issues WHERE id = ?', (iid,),
            ).fetchone()
            out = self._row_to_dict(row)
            out['is_new'] = True
            return out

    def get(self, issue_id: int) -> dict[str, Any] | None:
        with self._s.tx():
            self._ensure_table()
            row = self._s.conn.execute(
                'SELECT * FROM issues WHERE id = ?',
                (int(issue_id),),
            ).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list(
        self,
        *,
        status: str | None = None,
        category: str | None = None,
        severity: str | None = None,
        corpus: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if category is not None:
            self._validate(category=category)
        if severity is not None:
            self._validate(severity=severity)
        clauses: list[str] = []
        params: list[Any] = []
        if status == 'active':
            clauses.append("status IN ('open', 'in_progress', 'reproduced')")
        elif status == 'closed':
            clauses.append("status IN ('fixed', 'wontfix')")
        elif status is not None and status != 'all':
            self._validate(status=status)
            clauses.append('status = ?')
            params.append(status)
        if category is not None:
            clauses.append('category = ?')
            params.append(category)
        if severity is not None:
            clauses.append('severity = ?')
            params.append(severity)
        if corpus is not None:
            clauses.append('corpus = ?')
            params.append(canonical_corpus_name(corpus))
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ''
        params.append(max(1, int(limit)))
        with self._s.tx():
            self._ensure_table()
            rows = self._s.conn.execute(
                f'SELECT * FROM issues {where_sql} ORDER BY id DESC LIMIT ?',
                params,
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def update(
        self,
        issue_id: int,
        *,
        title: str | None = None,
        category: str | None = None,
        severity: str | None = None,
        status: str | None = None,
        corpus: str | None = None,
        metric: str | None = None,
        evidence: dict[str, Any] | None = None,
        repro_case: str | None = None,
        fix_commit: str | None = None,
        resolution: str | None = None,
        ts: str | None = None,
    ) -> dict[str, Any] | None:
        self._validate(category=category, severity=severity, status=status)
        if title is not None and not str(title).strip():
            raise ValueError('issue title must be non-empty')
        stamp = ts or log.now_str()
        with self._s.tx():
            self._ensure_table()
            row = self._s.conn.execute(
                'SELECT * FROM issues WHERE id = ?',
                (int(issue_id),),
            ).fetchone()
            if row is None:
                return None
            cur = self._row_to_dict(row)
            eff_title = str(title).strip() if title is not None else cur['title']
            eff_category = category if category is not None else cur['category']
            eff_severity = severity if severity is not None else cur['severity']
            eff_status = status if status is not None else cur['status']
            eff_corpus = (
                canonical_corpus_name(corpus) if corpus is not None else cur['corpus']
            )
            eff_metric = str(metric) if metric is not None else cur['metric']
            eff_repro = str(repro_case) if repro_case is not None else cur['repro_case']
            eff_commit = str(fix_commit) if fix_commit is not None else cur['fix_commit']
            eff_res = str(resolution) if resolution is not None else cur['resolution']
            eff_ev = dict(cur['evidence'])
            if evidence is not None:
                eff_ev.update(evidence)
            if eff_status in ISSUE_CLOSED_STATUSES:
                eff_closed = str(cur.get('closed_at') or '') or stamp
            else:
                eff_closed = ''
            self._s.conn.execute(
                'UPDATE issues SET title = ?, category = ?, severity = ?, status = ?, '
                'corpus = ?, metric = ?, evidence_json = ?, repro_case = ?, '
                'fix_commit = ?, resolution = ?, updated_at = ?, closed_at = ? '
                'WHERE id = ?',
                (
                    eff_title, eff_category, eff_severity, eff_status,
                    eff_corpus, eff_metric,
                    json.dumps(eff_ev, ensure_ascii=False, sort_keys=True),
                    eff_repro, eff_commit, eff_res, stamp, eff_closed,
                    int(issue_id),
                ),
            )
            updated = self._s.conn.execute(
                'SELECT * FROM issues WHERE id = ?',
                (int(issue_id),),
            ).fetchone()
            return self._row_to_dict(updated) if updated is not None else None

    def close(
        self,
        issue_id: int,
        *,
        status: str = 'fixed',
        fix_commit: str = '',
        resolution: str = '',
        evidence: dict[str, Any] | None = None,
        ts: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in ISSUE_CLOSED_STATUSES:
            raise ValueError(
                f'close status must be one of {sorted(ISSUE_CLOSED_STATUSES)}, '
                f'got {status!r}'
            )
        return self.update(
            issue_id,
            status=status,
            fix_commit=fix_commit if fix_commit else None,
            resolution=resolution if resolution else None,
            evidence=evidence,
            ts=ts,
        )

    def counts(self) -> dict[str, int]:
        with self._s.tx():
            self._ensure_table()
            rows = self._s.conn.execute(
                'SELECT status, COUNT(*) AS n FROM issues GROUP BY status',
            ).fetchall()
        by_status = {str(r['status']): int(r['n']) for r in rows}
        open_n = by_status.get('open', 0)
        in_prog_n = by_status.get('in_progress', 0)
        repro_n = by_status.get('reproduced', 0)
        fixed_n = by_status.get('fixed', 0)
        wontfix_n = by_status.get('wontfix', 0)
        return {
            'total': sum(by_status.values()),
            'active': open_n + in_prog_n + repro_n,
            'open': open_n,
            'in_progress': in_prog_n,
            'reproduced': repro_n,
            'fixed': fixed_n,
            'wontfix': wontfix_n,
        }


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
        self.perf_profiles = _PerfProfilesRepo(self)
        self.alerts = _AlertsRepo(self)
        self.issues = _IssuesRepo(self)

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
                has_meta = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
                ).fetchone()
                version = has_meta and conn.execute(
                    "SELECT value FROM meta WHERE key='schema_version'"
                ).fetchone()
                if not version or int(version[0]) < SCHEMA_VERSION:
                    conn.execute('BEGIN IMMEDIATE')
                    try:
                        # A second opener may have initialized while we waited for the lock.
                        current = conn.execute(
                            "SELECT value FROM meta WHERE key='schema_version'"
                        ).fetchone() if conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
                        ).fetchone() else None
                        if not current or int(current[0]) < SCHEMA_VERSION:
                            for stmt in _split_sql(schema_sql):
                                conn.execute(stmt)
                            conn.execute(
                                'INSERT INTO meta(key, value) VALUES ("schema_version", ?) '
                                'ON CONFLICT(key) DO UPDATE SET value = excluded.value',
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

    # ── Integrity Check ──────────────────────────────────────
    def check(self) -> list[str]:
        """Run SQLite integrity, foreign-key, and schema-version checks."""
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

        return issues


def _split_sql(sql: str) -> list[str]:
    """Split a simple schema SQL script into executable statements."""
    lines = [ln for ln in sql.splitlines() if not ln.lstrip().startswith('--')]
    joined = '\n'.join(lines)
    return [stmt.strip() for stmt in joined.split(';') if stmt.strip()]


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
