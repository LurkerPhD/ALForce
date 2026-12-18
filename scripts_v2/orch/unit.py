"""Checkpointed unit activity wrapper, cancellation bridge, and crash reconciliation.

Implements Plan §1.2, §2, and §4.3:
- Double idempotency: skip already-completed units via ``state.db``'s ``units`` table;
  backfill ``units`` from ``ALForce-Unit: <unit_key>`` git commit trailers on crash.
- Subprocess lifecycle: spawn with ``start_new_session=True``, record ``agent_pgid``
  in ``units``, emit periodic Temporal heartbeats, and trap ``CancelledError`` /
  ``KeyboardInterrupt`` to kill the entire process group (SIGTERM -> grace -> SIGKILL),
  salvage dirty diffs to ``.alforce/salvage/<unit_key>-<ts>.patch``, and rollback.
- ``u_reconcile_crash`` activity: reap orphan process groups, salvage & rollback dirty
  working trees, and backfill ``units`` from git trailers.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import contextvars
import select
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from temporalio import activity
from temporalio.exceptions import CancelledError

from .signals import (
    ACT_WF_LIFECYCLE,
    UnitResult,
    UnitStatus,
    WorkflowLifecycleInput,
)

UNIT_TRAILER_KEY = 'ALForce-Unit'
_TRAILER_RE = re.compile(r'^ALForce-Unit:\s*(\S+)\s*$', re.MULTILINE)
_SAFE_KEY_RE = re.compile(r'[^A-Za-z0-9._-]+')


def _open_store(db_path: str | Path | None = None):
    try:
        from edd.store import Store
    except ImportError:
        from scripts_v2.edd.store import Store  # type: ignore[no-redef]
    return Store(db_path)


def _in_activity() -> bool:
    try:
        return bool(activity.in_activity())
    except Exception:
        return False


def _activity_meta() -> tuple[str, str, int]:
    """Return ``(workflow_id, run_id, attempt)`` if running inside a Temporal activity."""
    if not _in_activity():
        return '', '', 1
    info = activity.info()
    return str(info.workflow_id), str(info.workflow_run_id), int(info.attempt)


# ── Content & worktree hash helpers (Plan §2.1) ──────────────────────────

def src_tree_hash(repo_root: str | Path, subdir: str = 'src') -> str:
    """Return ``git rev-parse HEAD:<subdir>`` (fast <5ms post-commit content hash).

    Returns ``''`` if the repository has no commits yet or *subdir* is absent
    from ``HEAD``.  Commits touching unrelated paths (e.g. ``docs/``) do not
    change this hash.
    """
    root = Path(repo_root)
    rel = subdir.strip().strip('/')
    spec = f'HEAD:{rel}' if rel else 'HEAD^{tree}'
    proc = subprocess.run(
        ['git', '-C', str(root), 'rev-parse', '--verify', '-q', spec],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ''
    return proc.stdout.strip()


def worktree_hash(repo_root: str | Path, subdir: str = 'src') -> str:
    """Return deterministic sha256 over ``HEAD:<subdir>`` + diff + untracked files.

    Used by pre-commit verification units (``u_tdd_targeted_verify``,
    ``u_tdd_full_regression``) so edits inside *subdir* invalidate the cache
    while unrelated edits outside *subdir* (e.g. ``docs/``) do not.
    """
    root = Path(repo_root)
    rel = subdir.strip().strip('/')
    h = hashlib.sha256()

    tree = src_tree_hash(root, rel)
    h.update(b'tree\0')
    h.update(tree.encode('utf-8'))
    h.update(b'\0')

    # Staged + unstaged tracked diff against HEAD (fallback to index diff if unborn HEAD).
    diff_cmd = ['git', '-C', str(root), 'diff', 'HEAD', '--']
    if rel:
        diff_cmd.append(rel)
    diff_proc = subprocess.run(diff_cmd, capture_output=True, check=False)
    if diff_proc.returncode != 0:
        fb_cmd = ['git', '-C', str(root), 'diff', '--']
        if rel:
            fb_cmd.append(rel)
        diff_proc = subprocess.run(fb_cmd, capture_output=True, check=False)
    h.update(b'diff\0')
    h.update(diff_proc.stdout or b'')
    h.update(b'\0')

    # Untracked (non-ignored) files under subdir, sorted deterministically.
    ls_cmd = ['git', '-C', str(root), 'ls-files', '--others', '--exclude-standard', '-z']
    if rel:
        ls_cmd.extend(['--', rel])
    ls_proc = subprocess.run(ls_cmd, capture_output=True, check=False)
    untracked_raw = ls_proc.stdout if ls_proc.returncode == 0 else b''
    untracked = sorted(p.decode('utf-8', errors='surrogateescape')
                       for p in untracked_raw.split(b'\0') if p)
    for rel_path in untracked:
        h.update(b'untracked\0')
        h.update(rel_path.encode('utf-8', errors='surrogateescape'))
        h.update(b'\0')
        fpath = root / rel_path
        try:
            if fpath.is_symlink():
                h.update(b'link\0')
                h.update(os.readlink(fpath).encode('utf-8', errors='surrogateescape'))
            elif fpath.is_file():
                h.update(b'file\0')
                h.update(fpath.read_bytes())
        except OSError:
            h.update(b'missing\0')
        h.update(b'\0')

    return h.hexdigest()


# ── Git trailer helpers ──────────────────────────────────────────────────

def format_unit_trailer(unit_key: str) -> str:
    """Return the canonical git commit trailer line for *unit_key*."""
    key = unit_key.strip()
    if not key:
        raise ValueError('unit_key must be non-empty')
    return f'{UNIT_TRAILER_KEY}: {key}'


def append_unit_trailer(message: str, unit_key: str) -> str:
    """Append ``ALForce-Unit: <unit_key>`` to *message* if not already present."""
    trailer = format_unit_trailer(unit_key)
    if trailer in message:
        return message
    base = message.rstrip('\n')
    if not base:
        return trailer + '\n'
    return f'{base}\n\n{trailer}\n'


def find_commits_with_unit_trailer(
    repo_root: str | Path,
    *,
    max_count: int = 500,
    history_base: str = '',
) -> list[tuple[str, str]]:
    """Scan git history in *repo_root* for ``ALForce-Unit: <unit_key>`` trailers.

    Returns a list of ``(commit_hash, unit_key)`` tuples in reverse chronological
    order (newest first).  Returns ``[]`` if the repository has no commits yet.
    """
    root = Path(repo_root)
    proc = subprocess.run(
        [
            'git',
            '-C',
            str(root),
            'log',
            f'-n{int(max_count)}',
            '--format=%H%x1f%B%x1e',
            *([f'{history_base}..HEAD'] if history_base else []),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return []
    found: list[tuple[str, str]] = []
    for record in proc.stdout.split('\x1e'):
        record = record.strip()
        if not record or '\x1f' not in record:
            continue
        commit_hash, body = record.split('\x1f', 1)
        commit_hash = commit_hash.strip()
        for match in _TRAILER_RE.finditer(body):
            found.append((commit_hash, match.group(1)))
    return found


# ── Process group helpers ────────────────────────────────────────────────

def pgid_is_alive(pgid: int) -> bool:
    """Return True if any process in process group *pgid* still exists."""
    if pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def kill_process_group(pgid: int, *, grace_s: float = 10.0) -> bool:
    """Send SIGTERM to process group *pgid*, wait *grace_s*, then SIGKILL.

    Returns True if the group was alive when signalled, False if already dead.
    """
    if pgid <= 0 or not pgid_is_alive(pgid):
        return False
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, OSError):
        return False
    except PermissionError:
        pass

    deadline = time.monotonic() + max(0.0, float(grace_s))
    while time.monotonic() < deadline:
        if not pgid_is_alive(pgid):
            return True
        time.sleep(0.05)

    if pgid_is_alive(pgid):
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        kill_deadline = time.monotonic() + 2.0
        while time.monotonic() < kill_deadline and pgid_is_alive(pgid):
            time.sleep(0.05)
    return True


# ── Git salvage & rollback helpers ───────────────────────────────────────

def _safe_filename_part(unit_key: str) -> str:
    cleaned = _SAFE_KEY_RE.sub('_', unit_key.strip()).strip('_')
    return cleaned or 'unit'


_ROLLBACK_SCOPES = {
    'et_agent': 'tests',
    'tdd_agent_fix': 'src',
    'tdd_repair_test': 'tests',
}


def _baseline_path(root: Path, unit_key: str, exec_id: int | None = None) -> Path:
    raw = f'{unit_key}:{exec_id}' if exec_id is not None else unit_key
    digest = hashlib.sha256(raw.encode()).hexdigest()
    return root / '.alforce' / 'rollback' / f'{digest}.json'


def _git(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ['git', '-C', str(root), *args], capture_output=True, check=True,
    ).stdout


def _dirty_paths(root: Path, scope: str) -> set[bytes]:
    # The index may differ from HEAD even when the working file matches HEAD.
    args = ('--no-renames', '--name-only', '-z', 'HEAD', '--', scope)
    paths = set(_git(root, 'diff', *args).split(b'\0'))
    paths.update(_git(root, 'diff', '--cached', *args).split(b'\0'))
    return paths


def _capture_rollback_baseline(
    root: Path, unit_key: str, kind: str, *, exec_id: int | None = None,
) -> None:
    """Persist only paths clean at entry; dirty and new files are never owned."""
    path = _baseline_path(root, unit_key, exec_id=exec_id)
    scope = _ROLLBACK_SCOPES.get(kind)
    baseline: dict[str, Any] = {'head': '', 'paths': [], 'scope': scope or ''}
    if scope:
        try:
            head = _git(root, 'rev-parse', 'HEAD').decode().strip()
            tracked = set(_git(root, 'ls-files', '-z', '--', scope).split(b'\0'))
            dirty = _dirty_paths(root, scope)
            baseline.update(head=head, paths=[os.fsdecode(p) for p in sorted(tracked - dirty) if p])
        except subprocess.CalledProcessError:
            pass  # No trustworthy baseline means salvage only.
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(baseline), encoding='utf-8')
    temp.replace(path)


def salvage_and_rollback(
    repo_root: str | Path,
    unit_key: str,
    *,
    exec_id: int | None = None,
    salvage_dir: str | Path | None = None,
    rollback: bool = True,
    dry_run: bool = False,
) -> Path | None:
    """Salvage binary diffs; restore only initially clean, owned tracked paths.

    Missing baselines and changed HEADs are salvage-only. New/untracked files
    remain on disk. Never reset the whole index or touch unrelated paths.
    """
    root = Path(repo_root)
    if not (root / '.git').exists():
        return None
    exclusions = ('--', '.', ':!.alforce', ':!.pi')
    try:
        status = _git(root, 'status', '--porcelain', *exclusions)
        if not status.strip():
            return None
        # Preserve both layers separately, including binary blobs and modes.
        staged = _git(root, 'diff', '--binary', '--cached', *exclusions)
        unstaged = _git(root, 'diff', '--binary', *exclusions)
    except subprocess.CalledProcessError:
        return None
    out_dir = Path(salvage_dir) if salvage_dir else root / '.alforce' / 'salvage'
    patch_path = out_dir / f'{_safe_filename_part(unit_key)}-{time.time_ns()}.patch'
    if dry_run:
        return patch_path
    out_dir.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(staged + unstaged or b'# git status\n' + status)
    if rollback:
        try:
            bpath = _baseline_path(root, unit_key, exec_id=exec_id)
            if not bpath.exists() and exec_id is not None:
                bpath = _baseline_path(root, unit_key)
            baseline = json.loads(bpath.read_text())
            head = _git(root, 'rev-parse', 'HEAD').decode().strip()
            scope = baseline.get('scope')
            paths = baseline['paths']
            if head == baseline['head'] and scope in _ROLLBACK_SCOPES.values():
                dirty = _dirty_paths(root, scope)
                owned = [p for p in paths if p.startswith(scope + '/')
                         and '..' not in Path(p).parts and os.fsencode(p) in dirty]
                if owned:
                    _git(root, '--literal-pathspecs', 'restore', '--source=' + head,
                         '--staged', '--worktree', '--', *owned)
        except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
            pass  # Preserve edits if provenance cannot be established.
    return patch_path


# ── Activity unit handle & wrapper ───────────────────────────────────────

class UnitHandle:
    """Execution helper passed into a checkpointed unit body.

    Provides ``heartbeat()``, ``record_pgid()``, and ``run_subprocess()`` with
    automatic Temporal cancellation handling, process-group cleanup, and salvage.
    """

    def __init__(
        self,
        unit_key: str,
        store: Any,
        *,
        exec_id: int | None = None,
        repo_root: Path | None = None,
        salvage_dir: Path | None = None,
    ):
        self.unit_key = unit_key
        self.store = store
        self.exec_id = exec_id
        self.repo_root = repo_root
        self.salvage_dir = salvage_dir
        self._active_pgid: int | None = None
        self.last_salvage_patch: Path | None = None

    def record_pgid(self, pgid: int | None) -> None:
        self._active_pgid = pgid
        self.store.units.set_agent_pgid(self.unit_key, pgid, exec_id=self.exec_id)

    def heartbeat(self, details: dict[str, Any] | None = None) -> None:
        payload = {'unit_key': self.unit_key}
        if details:
            payload.update(details)
        if _in_activity():
            activity.heartbeat(payload)

    def run_subprocess(
        self,
        cmd: list[str],
        *,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        heartbeat_interval: float = 15.0,
        grace_s: float = 10.0,
        on_line: Callable[[str], None] | None = None,
        rollback_on_cancel: bool = True,
    ) -> tuple[int, str]:
        """Run *cmd* in its own process group with heartbeats and cancel cleanup.

        On ``CancelledError`` or ``KeyboardInterrupt``, kills the entire child
        process group (``SIGTERM`` -> *grace_s* -> ``SIGKILL``), salvages any
        dirty git working tree, optionally rolls back tracked changes, marks
        the unit ``aborted`` in ``state.db``, and re-raises.
        """
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            errors='replace',
            bufsize=1,
            cwd=str(cwd) if cwd is not None else None,
            env=env,
            start_new_session=True,
        )
        try:
            pgid = os.getpgid(proc.pid)
        except OSError:
            pgid = proc.pid
        self.record_pgid(pgid)

        start_t = time.monotonic()
        last_hb = start_t
        deadline = None if timeout is None else start_t + timeout
        lines: list[str] = []
        output_bytes = 0

        def _emit_hb(force: bool = False) -> None:
            nonlocal last_hb
            now = time.monotonic()
            if force or (heartbeat_interval > 0 and now - last_hb >= heartbeat_interval):
                last_hb = now
                self.heartbeat({
                    'elapsed_s': round(now - start_t, 2),
                    'output_lines': len(lines),
                    'output_bytes': output_bytes,
                    'pgid': pgid,
                })

        try:
            _emit_hb(force=True)
            assert proc.stdout is not None
            while True:
                now = time.monotonic()
                if deadline is not None:
                    rem = deadline - now
                    if rem <= 0:
                        kill_process_group(pgid, grace_s=grace_s)
                        try:
                            proc.wait(timeout=2.0)
                        except subprocess.TimeoutExpired:
                            pass
                        return 124, ''.join(lines)
                    wait = min(rem, 0.5)
                else:
                    wait = 0.5
                if heartbeat_interval > 0:
                    wait = min(wait, max(0.05, heartbeat_interval - (now - last_hb)))

                ready, _, _ = select.select([proc.stdout], [], [], wait)
                if not ready:
                    _emit_hb()
                    continue
                line = proc.stdout.readline()
                if not line:
                    break
                lines.append(line)
                output_bytes += len(line.encode('utf-8', errors='replace'))
                if on_line is not None:
                    on_line(line)
                _emit_hb()

            rc = proc.wait(
                timeout=None if deadline is None else max(0.0, deadline - time.monotonic())
            )
            return int(rc), ''.join(lines)
        except (CancelledError, KeyboardInterrupt):
            kill_process_group(pgid, grace_s=grace_s)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
            self.record_pgid(None)
            if self.repo_root is not None:
                self.last_salvage_patch = salvage_and_rollback(
                    self.repo_root,
                    self.unit_key,
                    exec_id=self.exec_id,
                    salvage_dir=self.salvage_dir,
                    rollback=rollback_on_cancel,
                )
            self.store.units.finish(
                self.unit_key,
                status=UnitStatus.ABORTED.value,
                result={
                    'aborted': True,
                    'salvage_patch': (
                        str(self.last_salvage_patch) if self.last_salvage_patch else ''
                    ),
                },
            )
            raise
        except BaseException:
            kill_process_group(pgid, grace_s=grace_s)
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
            raise
        finally:
            if self._active_pgid is not None:
                self.record_pgid(None)


def run_unit(
    unit_key: str,
    fn: Callable[[UnitHandle], dict[str, Any] | UnitResult | None],
    *,
    kind: str = '',
    db_path: str | Path | None = None,
    repo_root: str | Path | None = None,
    salvage_dir: str | Path | None = None,
    rollback_on_cancel: bool = True,
    grace_s: float = 10.0,
    heartbeat_interval_s: float = 15.0,
    skip_if_completed: bool = True,
    corpus: str = '',
    stage: str = '',
    parent_workflow_id: str = '',
    parent_unit_key: str = '',
) -> UnitResult:
    """Execute *fn* as an idempotent, crash-safe checkpointed unit.

    1. If ``unit_key`` is already ``completed`` in ``state.db``, immediately
       returns its stored ``UnitResult`` with ``skipped=True`` without calling *fn*.
    2. Records a ``running`` row in ``units``.
    3. Executes ``fn(handle)``.
    4. On success, records ``completed`` with ``result_json`` and ``git_commit``.
    5. On ``CancelledError`` / ``KeyboardInterrupt``, kills any recorded process
       group, salvages dirty git state, marks ``aborted``, and re-raises.
    6. On other exceptions, marks ``failed`` and re-raises.
    """
    rroot = Path(repo_root) if repo_root is not None else None
    sdir = Path(salvage_dir) if salvage_dir is not None else None

    with _open_store(db_path) as store:
        if skip_if_completed:
            existing = store.units.get_completed(unit_key)
            if existing is not None:
                return UnitResult(
                    unit_key=unit_key,
                    status=UnitStatus.COMPLETED.value,
                    data=dict(existing.get('result') or {}),
                    git_commit=str(existing.get('git_commit') or ''),
                    skipped=True,
                )

        wf_id, run_id, attempt = _activity_meta()
        exec_id = store.units.start(
            unit_key,
            workflow_id=wf_id,
            run_id=run_id,
            parent_workflow_id=parent_workflow_id,
            parent_unit_key=parent_unit_key,
            corpus=corpus,
            stage=stage,
            kind=kind,
            attempt=attempt,
        )
        if rroot is not None:
            _capture_rollback_baseline(
                rroot, unit_key, kind if rollback_on_cancel else '', exec_id=exec_id,
            )
        handle = UnitHandle(
            unit_key,
            store,
            exec_id=exec_id,
            repo_root=rroot,
            salvage_dir=sdir,
        )
        hb_stop = threading.Event()
        hb_thread: threading.Thread | None = None
        if _in_activity() and heartbeat_interval_s > 0:
            act_ctx = contextvars.copy_context()
            started_m = time.monotonic()

            def _hb_loop() -> None:
                while not hb_stop.wait(heartbeat_interval_s):
                    try:
                        act_ctx.run(
                            handle.heartbeat,
                            {'elapsed_s': round(time.monotonic() - started_m, 2)},
                        )
                    except Exception:
                        break

            hb_thread = threading.Thread(
                target=_hb_loop,
                name=f'alforce-hb-{unit_key[:24]}',
                daemon=True,
            )
            hb_thread.start()
        try:
            raw = fn(handle)
        except (CancelledError, KeyboardInterrupt):
            if handle._active_pgid is not None:
                kill_process_group(handle._active_pgid, grace_s=grace_s)
                handle.record_pgid(None)
            cur = store.conn.execute(
                'SELECT status FROM units WHERE id = ?', (exec_id,),
            ).fetchone()
            if cur is None or str(cur['status']) != UnitStatus.ABORTED.value:
                patch = None
                if rroot is not None:
                    patch = salvage_and_rollback(
                        rroot,
                        unit_key,
                        exec_id=exec_id,
                        salvage_dir=sdir,
                        rollback=rollback_on_cancel,
                    )
                store.units.finish(
                    unit_key,
                    exec_id=exec_id,
                    status=UnitStatus.ABORTED.value,
                    result={
                        'aborted': True,
                        'salvage_patch': str(patch) if patch else '',
                    },
                )
            raise
        except BaseException as exc:
            if handle._active_pgid is not None:
                kill_process_group(handle._active_pgid, grace_s=grace_s)
                handle.record_pgid(None)
            store.units.finish(
                unit_key,
                exec_id=exec_id,
                status=UnitStatus.FAILED.value,
                result={'error': str(exc)},
            )
            raise
        finally:
            hb_stop.set()
            if hb_thread is not None:
                hb_thread.join(timeout=2.0)

        if isinstance(raw, UnitResult):
            res = raw
        elif isinstance(raw, dict):
            git_commit = str(raw.get('git_commit', ''))
            res = UnitResult(
                unit_key=unit_key,
                status=UnitStatus.COMPLETED.value,
                data=raw,
                git_commit=git_commit,
                skipped=False,
            )
        else:
            res = UnitResult(
                unit_key=unit_key,
                status=UnitStatus.COMPLETED.value,
                data={},
                skipped=False,
            )

        store.units.finish(
            unit_key,
            exec_id=exec_id,
            status=res.status,
            result=res.data,
            git_commit=res.git_commit,
        )
        return res


# ── Crash reconciliation activity (Plan §4.3) ────────────────────────────

@dataclass
class ReconcileCrashInput:
    """JSON-serializable input for :func:`u_reconcile_crash`."""

    repo_root: str
    db_path: str = ''
    active_unit_keys: list[str] = field(default_factory=list)
    active_workflow_ids: list[str] = field(default_factory=list)
    salvage_dir: str = ''
    dry_run: bool = False
    grace_s: float = 10.0
    max_git_commits: int = 500


def _proc_start_epoch(pid: int) -> float | None:
    """Return process start timestamp in UNIX epoch seconds on Linux, else None."""
    try:
        stat_txt = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8', errors='replace')
        rparen = stat_txt.rfind(')')
        if rparen < 0:
            return None
        fields = stat_txt[rparen + 2:].split()
        starttime_ticks = int(fields[19])
        clk_tck = os.sysconf('SC_CLK_TCK')
        btime: float | None = None
        for line in Path('/proc/stat').read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('btime '):
                btime = float(line.split()[1])
                break
        if btime is None or clk_tck <= 0:
            return None
        return btime + (starttime_ticks / float(clk_tck))
    except (OSError, ValueError, IndexError):
        return None


def _pgid_matches_unit_start(pgid: int, started: str, agent_started: str) -> bool:
    """Return False if ``pgid``'s live process started outside the recorded unit window."""
    ref_ts = (agent_started or '').strip() or (started or '').strip()
    if not ref_ts:
        return True
    try:
        import datetime as _dt
        ref_epoch = _dt.datetime.strptime(ref_ts, '%Y-%m-%d %H:%M:%S').timestamp()
    except ValueError:
        return True
    proc_epoch = _proc_start_epoch(pgid)
    if proc_epoch is None:
        return True
    if agent_started and agent_started.strip():
        return (ref_epoch - 15.0) <= proc_epoch <= (ref_epoch + 120.0)
    return proc_epoch >= (ref_epoch - 15.0)


def reconcile_crash(
    repo_root: str | Path,
    db_path: str | Path | None = None,
    *,
    active_unit_keys: list[str] | tuple[str, ...] = (),
    active_workflow_ids: list[str] | tuple[str, ...] = (),
    salvage_dir: str | Path | None = None,
    dry_run: bool = False,
    grace_s: float = 10.0,
    max_git_commits: int = 500,
) -> dict[str, Any]:
    """Reconcile orphan processes, dirty git trees, and missing DB rows (Plan §4.3).

    Steps:
      1. Kill any still-alive orphan process groups recorded in ``units``
         (``status='running'`` or ``agent_pgid IS NOT NULL``) whose ``unit_key``
         is not in *active_unit_keys* and ``workflow_id`` not in
         *active_workflow_ids*, and mark those rows ``crashed`` using the
         unit's last recorded event timestamp (``MAX(events.ts)``).
      2. Only for orphan units, salvage dirty changes. Restore initially clean
         tracked paths from a persisted ownership baseline when HEAD matches
         and no active units share the worktree. Otherwise preserve all edits
         (no writes when *dry_run* is True).
      3. Scan ``git log`` for ``ALForce-Unit: <unit_key>`` trailers; backfill
         any unit not yet marked ``completed``.
    """
    from alcorpora.verify import log

    root = Path(repo_root).resolve()
    active = set(active_unit_keys)
    active_wfs = {str(w) for w in active_workflow_ids if w}
    sdir = Path(salvage_dir) if salvage_dir else (root / '.alforce' / 'salvage')
    if not db_path:
        try:
            from edd import store as store_mod
        except ImportError:
            from scripts_v2.edd import store as store_mod  # type: ignore[no-redef]
        db_path = store_mod.db_path_for_repo(root)

    killed_pgids: list[int] = []
    aborted_units: list[str] = []
    aborted_execs: list[tuple[str, int]] = []
    backfilled_units: list[str] = []
    salvage_patch: str = ''
    now_ts = log.now_str()

    with _open_store(db_path) as store:
        # 1. Orphan process groups & stale RUNNING rows
        rows = store.conn.execute(
            'SELECT id, unit_key, workflow_id, run_id, corpus, stage, status, '
            'agent_pgid, agent_started, started FROM units '
            'WHERE status = "running" OR agent_pgid IS NOT NULL '
            'ORDER BY id ASC'
        ).fetchall()
        for row in rows:
            exec_id = int(row['id'])
            ukey = str(row['unit_key'])
            wf_id = str(row['workflow_id'] or '')
            run_id = str(row['run_id'] or '')
            started = str(row['started'] or '')
            agent_started = str(row['agent_started'] or '')
            if ukey in active or (wf_id and wf_id in active_wfs):
                continue
            pgid = row['agent_pgid']
            if pgid is not None and int(pgid) > 0:
                if pgid_is_alive(int(pgid)) and _pgid_matches_unit_start(int(pgid), started, agent_started):
                    if not dry_run:
                        kill_process_group(int(pgid), grace_s=grace_s)
                    killed_pgids.append(int(pgid))
            ev_row = store.conn.execute(
                'SELECT MAX(ts) FROM events '
                'WHERE unit_key = ? AND (? = "" OR workflow_id = ?) '
                'AND (? = "" OR ts >= ?)',
                (ukey, wf_id, wf_id, started, started),
            ).fetchone()
            last_ts = (
                str(ev_row[0])
                if (ev_row is not None and ev_row[0])
                else (started or now_ts)
            )
            if not dry_run:
                store.units.finish(
                    ukey,
                    exec_id=exec_id,
                    status=UnitStatus.CRASHED.value,
                    outcome=UnitStatus.CRASHED.value,
                    finished=last_ts,
                    result={
                        'reconciled_crash': True,
                        'last_event_ts': last_ts,
                        'detected_at': now_ts,
                    },
                )
                store.events.emit(
                    'unit.crashed',
                    {
                        'unit_key': ukey,
                        'last_event_ts': last_ts,
                        'detected_at': now_ts,
                        'exec_id': exec_id,
                    },
                    run_id=run_id,
                    workflow_id=wf_id,
                    unit_key=ukey,
                    span='unit',
                    ts=last_ts,
                )
            aborted_units.append(ukey)
            aborted_execs.append((ukey, exec_id))

        # Never roll back shared checkout paths while ANY active unit or active
        # workflow shares the repository; salvage patches still capture diffs.
        allow_rollback = not active and not active_wfs
        for salvage_label, orphan_exec_id in aborted_execs:
            patch = salvage_and_rollback(
                root, salvage_label, exec_id=orphan_exec_id,
                salvage_dir=sdir, rollback=allow_rollback, dry_run=dry_run,
            )
            if patch is not None:
                salvage_patch = str(patch)

        # 3. Backfill units committed to git with ALForce-Unit trailer
        for commit_hash, ukey in find_commits_with_unit_trailer(
            root, max_count=max_git_commits, history_base=store.meta.get('history_base')
        ):
            existing = store.units.get_completed(ukey)
            if existing is not None:
                continue
            if not dry_run:
                store.units.finish(
                    ukey,
                    status=UnitStatus.COMPLETED.value,
                    git_commit=commit_hash,
                    result={'backfilled_from_git': True, 'git_commit': commit_hash},
                )
            backfilled_units.append(ukey)

    return {
        'killed_pgids': killed_pgids,
        'aborted_units': aborted_units,
        'crashed_units': list(aborted_units),
        'salvage_patch': salvage_patch,
        'backfilled_units': backfilled_units,
        'dry_run': bool(dry_run),
    }


@activity.defn(name='u_reconcile_crash')
def u_reconcile_crash(inp: ReconcileCrashInput) -> dict[str, Any]:
    """Temporal activity entry point for crash reconciliation (Plan §4.3)."""
    return reconcile_crash(
        inp.repo_root,
        inp.db_path or None,
        active_unit_keys=inp.active_unit_keys,
        active_workflow_ids=inp.active_workflow_ids,
        salvage_dir=inp.salvage_dir or None,
        dry_run=inp.dry_run,
        grace_s=inp.grace_s,
        max_git_commits=inp.max_git_commits,
    )


def record_workflow_lifecycle(
    inp: WorkflowLifecycleInput,
    *,
    workflow_id: str = '',
    run_id: str = '',
) -> dict[str, Any]:
    """Persist top-level workflow enter/exit lifecycle node and event."""
    from alcorpora.verify import log

    try:
        from edd import store as store_mod
    except ImportError:
        from scripts_v2.edd import store as store_mod  # type: ignore[no-redef]

    root = Path(inp.repo_root).resolve() if inp.repo_root else None
    dpath = (
        Path(inp.db_path).resolve()
        if inp.db_path
        else (store_mod.db_path_for_repo(root) if root is not None else store_mod.default_db_path())
    )
    wf_id, r_id, _attempt = _activity_meta()
    if workflow_id:
        wf_id = workflow_id
    if run_id:
        r_id = run_id

    raw_corpus = store_mod.canonical_corpus_name(inp.corpus)
    if raw_corpus:
        corpus = raw_corpus
    elif inp.config_path:
        corpus = store_mod.resolve_corpus('', inp.config_path, fallback='')
    else:
        corpus = ''

    phase = 'exit' if inp.phase == 'exit' else 'enter'
    ts = log.now_str()

    with _open_store(dpath) as s:
        if phase == 'enter':
            ukey = f'wf:enter:{wf_id}:{r_id}'
            dup = s.conn.execute(
                'SELECT 1 FROM units WHERE unit_key = ? LIMIT 1', (ukey,),
            ).fetchone()
            reentry = bool(
                corpus
                and s.conn.execute(
                    'SELECT 1 FROM units WHERE corpus = ? AND workflow_id != ? LIMIT 1',
                    (corpus, wf_id),
                ).fetchone()
            )
            res: dict[str, Any] = {
                'phase': 'enter',
                'workflow_type': inp.workflow_type,
                'reentry': reentry,
                'action': inp.action,
                'agent': inp.agent,
            }
            if dup is None:
                eid = s.units.start(
                    ukey,
                    workflow_id=wf_id,
                    run_id=r_id,
                    parent_workflow_id=inp.parent_workflow_id,
                    corpus=corpus,
                    stage=inp.stage,
                    kind='wf_enter',
                    started=ts,
                )
                s.units.finish(
                    ukey,
                    exec_id=eid,
                    status=UnitStatus.COMPLETED.value,
                    outcome='ok',
                    result=res,
                    finished=ts,
                )
                s.events.emit(
                    'workflow.enter',
                    {
                        'workflow_type': inp.workflow_type,
                        'corpus': corpus,
                        'stage': inp.stage,
                        'reentry': reentry,
                        'action': inp.action,
                        'agent': inp.agent,
                    },
                    run_id=r_id,
                    workflow_id=wf_id,
                    unit_key=ukey,
                    span='workflow',
                    ts=ts,
                )
            return {'unit_key': ukey, 'corpus': corpus, 'reentry': reentry}

        ukey = f'wf:exit:{wf_id}:{r_id}'
        dup = s.conn.execute(
            'SELECT 1 FROM units WHERE unit_key = ? LIMIT 1', (ukey,),
        ).fetchone()
        raw_status = (inp.status or 'completed').lower()
        st_val = (
            raw_status
            if raw_status in ('completed', 'paused', 'aborted', 'failed')
            else 'completed'
        )
        res = {
            'phase': 'exit',
            'workflow_type': inp.workflow_type,
            'status': st_val,
            'reason': inp.reason,
            'exit_code': int(inp.exit_code),
        }
        if dup is None:
            eid = s.units.start(
                ukey,
                workflow_id=wf_id,
                run_id=r_id,
                parent_workflow_id=inp.parent_workflow_id,
                corpus=corpus,
                stage=inp.stage,
                kind='wf_exit',
                started=ts,
            )
            s.units.finish(
                ukey,
                exec_id=eid,
                status=st_val,
                outcome=store_mod.derive_unit_outcome(st_val, res),
                result=res,
                finished=ts,
            )
            s.events.emit(
                'workflow.exit',
                {
                    'workflow_type': inp.workflow_type,
                    'corpus': corpus,
                    'stage': inp.stage,
                    'status': st_val,
                    'reason': inp.reason,
                    'exit_code': int(inp.exit_code),
                },
                run_id=r_id,
                workflow_id=wf_id,
                unit_key=ukey,
                span='workflow',
                ts=ts,
            )
        return {'unit_key': ukey, 'corpus': corpus, 'status': st_val}


@activity.defn(name=ACT_WF_LIFECYCLE)
def u_wf_lifecycle(inp: WorkflowLifecycleInput) -> dict[str, Any]:
    """Temporal activity wrapper for :func:`record_workflow_lifecycle`."""
    return record_workflow_lifecycle(inp)
