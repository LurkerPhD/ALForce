"""Tests for P3 Temporal orchestration infrastructure and Lane A bugfixes.

Covers:
1. Lane A bugfixes:
   - agent_runner.py kills child process group on KeyboardInterrupt / CancelledError.
   - reconcile._cpp_candidates_missing requires _pipeline_done sentinel.
2. Unit tests for WorkflowConfig, CtxShim, WorkerController, CLI, git trailers.
3. All 5 P0 Temporal spike checks ported onto scripts_v2/orch/:
   (1) live heartbeat details
   (2) request_stop pauses at unit boundary without killing running subprocess
   (3) idempotent unit skip & Temporal SQLite persistence across server restart
   (4) abort cancels via heartbeat, kills child process group (0 orphans), salvages & rolls back
   (5) u_reconcile_crash kills orphan pgid, salvages dirty tree, backfills ALForce-Unit trailers
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import signal
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, CancelledError

from orch.signals import (
    ABORTED,
    AbortPayload,
    COMPLETED,
    PAUSED,
    QUERY_STATUS,
    RUNNING,
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    StopPayload,
    UnitResult,
    UnitStatus,
)

with workflow.unsafe.imports_passed_through():
    import pytest
    from temporalio.worker import Worker

    from edd import reconcile, todo_v2
    from edd.store import Store
    from orch.cli import build_parser, register_orch_subcommands
    from orch.client import (
        connect_client,
        server_down,
        server_status,
        server_up,
        signal_abort,
        signal_stop,
        start_workflow,
    )
    from orch.ctx_shim import CtxShim, WorkflowConfig
    from orch.unit import (
        ReconcileCrashInput,
        append_unit_trailer,
        find_commits_with_unit_trailer,
        format_unit_trailer,
        pgid_is_alive,
        reconcile_crash,
        run_unit,
        u_reconcile_crash,
    )
    from orch.worker import WorkerController
    from util import agent_runner


# ── Helpers ──────────────────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _init_git_repo(repo: Path) -> str:
    """Create a minimal git repo with one tracked file and return HEAD sha."""
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Tester'], check=True)
    (repo / 'tracked.txt').write_text('original\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', 'tracked.txt'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', 'init'], check=True)
    res = subprocess.run(
        ['git', '-C', str(repo), 'rev-parse', 'HEAD'],
        capture_output=True, text=True, check=True,
    )
    return res.stdout.strip()


def _wait_for_file(path: Path, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            txt = path.read_text(encoding='utf-8').strip()
            if txt:
                return txt
        time.sleep(0.05)
    raise TimeoutError(f'file {path} not populated within {timeout}s')


async def _async_wait_for_file(path: Path, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            txt = path.read_text(encoding='utf-8').strip()
            if txt:
                return txt
        await asyncio.sleep(0.05)
    raise TimeoutError(f'file {path} not populated within {timeout}s')


def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


# ── 1. Lane A Bugfix Regression Tests ────────────────────────────────────

@pytest.mark.parametrize('exc_cls', [KeyboardInterrupt, CancelledError])
def test_agent_runner_kills_child_process_group_on_interrupt(tmp_path, exc_cls):
    """Bugfix 1: _stream_process / _run_task must kill child + grandchild on interrupt."""
    pids_file = tmp_path / 'pids.json'
    script = (
        'import json, os, subprocess, sys, time\n'
        'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
        f'open({str(pids_file)!r}, "w").write(json.dumps({{"child": os.getpid(), "grandchild": gc.pid}}))\n'
        'print("ready", flush=True)\n'
        'time.sleep(60)\n'
    )
    proc = agent_runner._spawn([sys.executable, '-c', script])
    out = io.StringIO()

    def _raise_on_hb(_info):
        raise exc_cls('simulated interrupt')

    with pytest.raises(exc_cls):
        agent_runner._stream_process(
            proc,
            out,
            on_heartbeat=_raise_on_hb,
            heartbeat_interval=0.15,
        )

    raw = _wait_for_file(pids_file, timeout=2.0)
    pids = json.loads(raw)
    assert _wait_dead(pids['child'], timeout=5.0), f"child {pids['child']} leaked"
    assert _wait_dead(pids['grandchild'], timeout=5.0), f"grandchild {pids['grandchild']} leaked"


def test_reconcile_rejects_half_converted_cpp_candidates_without_sentinel(tmp_path, monkeypatch):
    """Bugfix 2: _cpp_candidates_missing MUST require _pipeline_done sentinel."""
    cpp = tmp_path / 'cpp_candidates'
    (cpp / 'sub').mkdir(parents=True)
    (cpp / 'a.cpp').write_text('// partial conversion\n', encoding='utf-8')
    (cpp / 'sub' / 'b.cpp').write_text('// partial conversion\n', encoding='utf-8')

    class Ctx:
        cpp_candidates = cpp
        build_curr = tmp_path / 'curr'
        def pass_wip_set(self):
            return set()

    # Half-converted directory without _pipeline_done MUST be treated as missing.
    assert reconcile._cpp_candidates_missing(Ctx()) is True

    called = []
    monkeypatch.setattr(
        reconcile.f2c, 'run',
        lambda ctx, **kw: (called.append(kw), (ctx.cpp_candidates.mkdir(parents=True, exist_ok=True), (ctx.cpp_candidates / '_pipeline_done').touch())),
    )
    assert reconcile.ensure_current(Ctx()) is True
    assert len(called) == 1
    assert reconcile._cpp_candidates_missing(Ctx()) is False


# ── 2. Unit Tests: WorkflowConfig, CtxShim, Trailers, Worker, CLI ────────

def test_workflow_config_json_roundtrip_and_validation():
    wf = WorkflowConfig(
        config_path='/tmp/corpus.json',
        repo_root='/tmp/repo',
        db_path='/tmp/state.db',
        corpus='build_demo',
        mode='release',
        strategy='rotate',
        agent='claude',
        dry_run=True,
        fix=True,
        keep_going=True,
        advance=5,
        max_iter=20,
        build_dir_override='/tmp/custom_build',
        entry_id='gap_001',
        extra_args={'flag': True, 'items': ['a', 'b']},
    )
    raw = wf.to_json()
    restored = WorkflowConfig.from_json(raw)
    assert restored == wf

    # Non-JSON-serializable values must be rejected immediately.
    with pytest.raises(TypeError):
        WorkflowConfig(config_path=Path('/tmp/corpus.json'))  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        WorkflowConfig(extra_args={'ns': argparse.Namespace(a=1)})


def test_ctx_shim_reconstructs_flow_ctx_and_edd_ctx(tmp_path):
    db_path = tmp_path / 'state.db'
    with Store(db_path) as s:
        entry = todo_v2.Entry(
            id='gap_demo',
            status=todo_v2.TodoStatus.OPEN,
            kind='e2e_single',
            stem='foo',
            test='tests/foo.f90',
            fail_type=todo_v2.FailType.BUILD_FAIL,
            configs=['i8_gfortran'],
        )
        s.todo.upsert(entry)
        s.stems.replace_all('build_demo', {'a': 'PASS', 'b': 'WIP'})
        s.stems.set_fix_attempt('build_demo', 'b', 2)

    # 1. TDD / FlowCtx mode
    tdd_cfg = WorkflowConfig(
        repo_root=str(tmp_path),
        db_path=str(db_path),
        agent='codex',
        max_iter=7,
        entry_id='gap_demo',
    )
    fctx = CtxShim.from_config(tdd_cfg)
    assert fctx.root == tmp_path.resolve()
    assert fctx.todo_path == db_path
    assert fctx.args.agent == 'codex'
    assert fctx.args.max_iterations == 7
    assert fctx.entry is not None
    assert fctx.entry.id == 'gap_demo'

    # 2. EDD / EddContext mode
    target = tmp_path / 'build_demo'
    target.mkdir()
    src_dir = tmp_path / 'src_f'
    src_dir.mkdir()
    (src_dir / 'a.f90').write_text('end\n', encoding='utf-8')
    proto_file = tmp_path / 'protocol.json'
    proto_file.write_text(json.dumps({
        'protocol_version': 1,
        'compile_commands': [],
        'products': [],
    }), encoding='utf-8')
    cfg_file = tmp_path / 'demo.json'
    cfg_file.write_text(json.dumps({
        'name': 'demo',
        'target_dir': str(target),
        'source_dir': str(src_dir),
        'protocol': 'protocol.json',
    }), encoding='utf-8')

    edd_cfg = WorkflowConfig(
        config_path=str(cfg_file),
        db_path=str(db_path),
        corpus='build_demo',
        mode='debug',
        strategy='rotate',
        build_dir_override=str(tmp_path / 'override_curr'),
    )
    ectx = CtxShim.from_config(edd_cfg, resolve_plan=False)
    assert ectx.pause is None
    assert ectx.stem_status == {'a': 'PASS', 'b': 'WIP'}
    assert ectx.fix_attempts['b'] == 2
    assert ectx.build_curr == tmp_path / 'override_curr'
    assert ectx.use_latest is False


def test_git_trailer_helpers(tmp_path):
    assert format_unit_trailer('u_tdd_fix:gap_1:1') == 'ALForce-Unit: u_tdd_fix:gap_1:1'
    msg = append_unit_trailer('fix: something', 'u_tdd_fix:gap_1:1')
    assert msg.endswith('ALForce-Unit: u_tdd_fix:gap_1:1\n')
    # Idempotent append
    assert append_unit_trailer(msg, 'u_tdd_fix:gap_1:1') == msg

    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    (repo / 'tracked.txt').write_text('v2\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', 'tracked.txt'], check=True)
    subprocess.run(
        ['git', '-C', str(repo), 'commit', '-q', '-m', msg],
        check=True,
    )
    commits = find_commits_with_unit_trailer(repo)
    assert len(commits) == 1
    assert commits[0][1] == 'u_tdd_fix:gap_1:1'


def test_worker_controller_two_stage_signals():
    events: list[tuple[str, str]] = []

    class FakeHandle:
        def __init__(self, wf_id: str):
            self.wf_id = wf_id

        async def signal(self, sig_name: str, payload: Any) -> None:
            events.append((sig_name, self.wf_id))

    class FakeWf:
        def __init__(self, wf_id: str):
            self.id = wf_id

    class FakeClient:
        async def list_workflows(self, query: str = ''):
            for wf in (FakeWf('wf-1'), FakeWf('wf-2')):
                yield wf

        def get_workflow_handle(self, wf_id: str):
            return FakeHandle(wf_id)

    class FakeWorker:
        def __init__(self):
            self.shutdown_called = 0

        async def shutdown(self):
            self.shutdown_called += 1

    async def _exercise():
        worker = FakeWorker()
        ctrl = WorkerController(FakeClient(), worker, on_log=lambda _m: None)
        dummy_task = asyncio.create_task(asyncio.sleep(60))
        ctrl.attach_task(dummy_task)

        # First SIGINT -> request_stop + graceful shutdown
        mode1 = await ctrl.handle_signal(signal.SIGINT)
        assert mode1 == 'stop'
        assert ('request_stop', 'wf-1') in events
        assert ('request_stop', 'wf-2') in events
        await asyncio.sleep(0)
        assert worker.shutdown_called == 1
        assert not dummy_task.cancelled()

        # Second SIGINT -> abort + cancel worker task
        mode2 = await ctrl.handle_signal(signal.SIGINT)
        assert mode2 == 'abort'
        assert ('abort', 'wf-1') in events
        assert ('abort', 'wf-2') in events
        await asyncio.sleep(0)
        assert dummy_task.cancelled()

    asyncio.run(_exercise())


def test_cli_subcommands_mount_cleanly():
    ap = argparse.ArgumentParser(prog='alforce')
    sub = ap.add_subparsers(dest='cmd', required=True)
    register_orch_subcommands(sub)

    for argv in (
        ['server', 'up', '--address', '127.0.0.1:7299'],
        ['server', 'down'],
        ['server', 'status', '--json'],
        ['worker', '--task-queue', 'alforce', '--max-workers', '4'],
        ['run', '--workflow', 'EddWorkflow', '-c', 'cfg.json', '--fix'],
        ['resume', '--workflow', 'TddWorkflow', '--entry', 'gap_1'],
        ['stop', 'wf-123', '--reason', 'maintenance'],
        ['abort', 'wf-123', '--reason', 'stuck'],
    ):
        ns = ap.parse_args(argv)
        assert callable(ns.func)

    # Standalone parser works too.
    standalone = build_parser()
    ns2 = standalone.parse_args(['server', 'status'])
    assert ns2.cmd == 'server' and ns2.server_cmd == 'status'


# ── 3. Temporal Integration Tests (Ported 5 P0 Spike Checks) ─────────────

@dataclass
class _SubprocActInput:
    unit_key: str
    db_path: str
    repo_root: str
    script: str
    heartbeat_interval: float = 0.2
    grace_s: float = 1.0


@dataclass
class _CounterActInput:
    unit_key: str
    db_path: str
    counter_file: str


@dataclass
class _TwoUnitWfInput:
    db_path: str
    repo_root: str
    u1_key: str
    u1_script: str
    u2_key: str
    u2_script: str


@dataclass
class _IdemWfInput:
    db_path: str
    u1_key: str
    u2_key: str
    counter_file: str


@activity.defn(name='test_subproc_unit')
def _act_subproc_unit(inp: _SubprocActInput) -> UnitResult:
    def _body(handle):
        rc, out = handle.run_subprocess(
            [sys.executable, '-c', inp.script],
            heartbeat_interval=inp.heartbeat_interval,
            grace_s=inp.grace_s,
        )
        return {'rc': rc, 'out': out}

    return run_unit(
        inp.unit_key,
        _body,
        kind='test_subproc',
        db_path=inp.db_path,
        repo_root=inp.repo_root or None,
        grace_s=inp.grace_s,
    )


@activity.defn(name='test_counter_unit')
def _act_counter_unit(inp: _CounterActInput) -> UnitResult:
    def _body(_handle):
        p = Path(inp.counter_file)
        cur = int(p.read_text(encoding='utf-8')) if p.is_file() else 0
        p.write_text(str(cur + 1), encoding='utf-8')
        return {'count': cur + 1}

    return run_unit(
        inp.unit_key,
        _body,
        kind='test_counter',
        db_path=inp.db_path,
    )


@workflow.defn(name='TestTwoUnitWorkflow')
class _TestTwoUnitWorkflow:
    def __init__(self) -> None:
        self._stop_requested = False
        self._abort_requested = False
        self._status = RUNNING
        self._active_task: asyncio.Task[Any] | None = None

    @workflow.signal(name=SIGNAL_REQUEST_STOP)
    def request_stop(self, _payload: StopPayload) -> None:
        self._stop_requested = True

    @workflow.signal(name=SIGNAL_ABORT)
    def abort(self, _payload: AbortPayload) -> None:
        self._abort_requested = True
        if self._active_task is not None and not self._active_task.done():
            self._active_task.cancel()

    @workflow.query(name=QUERY_STATUS)
    def status(self) -> str:
        return self._status

    async def _run_act(self, inp: _SubprocActInput) -> UnitResult:
        self._active_task = asyncio.create_task(
            workflow.execute_activity(
                _act_subproc_unit,
                inp,
                start_to_close_timeout=timedelta(seconds=60),
                heartbeat_timeout=timedelta(seconds=10),
                cancellation_type=workflow.ActivityCancellationType.WAIT_CANCELLATION_COMPLETED,
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        )
        try:
            return await self._active_task
        finally:
            self._active_task = None

    @workflow.run
    async def run(self, inp: _TwoUnitWfInput) -> dict[str, Any]:
        try:
            r1 = await self._run_act(_SubprocActInput(
                unit_key=inp.u1_key,
                db_path=inp.db_path,
                repo_root=inp.repo_root,
                script=inp.u1_script,
            ))
        except (ActivityError, CancelledError):
            if self._abort_requested:
                self._status = ABORTED
                return {'status': ABORTED}
            raise

        if self._abort_requested:
            self._status = ABORTED
            return {'status': ABORTED}
        if self._stop_requested:
            self._status = PAUSED
            return {'status': PAUSED, 'u1': r1.status}

        try:
            r2 = await self._run_act(_SubprocActInput(
                unit_key=inp.u2_key,
                db_path=inp.db_path,
                repo_root=inp.repo_root,
                script=inp.u2_script,
            ))
        except (ActivityError, CancelledError):
            if self._abort_requested:
                self._status = ABORTED
                return {'status': ABORTED}
            raise

        self._status = COMPLETED
        return {'status': COMPLETED, 'u1': r1.status, 'u2': r2.status}


@workflow.defn(name='TestIdemWorkflow')
class _TestIdemWorkflow:
    @workflow.run
    async def run(self, inp: _IdemWfInput) -> dict[str, Any]:
        r1 = await workflow.execute_activity(
            _act_counter_unit,
            _CounterActInput(inp.u1_key, inp.db_path, inp.counter_file),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        r2 = await workflow.execute_activity(
            _act_counter_unit,
            _CounterActInput(inp.u2_key, inp.db_path, inp.counter_file),
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        return {
            'status': COMPLETED,
            'u1_skipped': r1.skipped,
            'u2_skipped': r2.skipped,
        }


@workflow.defn(name='TestReconcileWorkflow')
class _TestReconcileWorkflow:
    @workflow.run
    async def run(self, inp: ReconcileCrashInput) -> dict[str, Any]:
        return await workflow.execute_activity(
            u_reconcile_crash,
            inp,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )


@pytest.fixture(scope='module')
def temporal_server(tmp_path_factory):
    """Start an isolated SQLite-backed Temporal dev server for this test module."""
    base = tmp_path_factory.mktemp('temporal_orch')
    port = _free_port()
    ui_port = _free_port()
    address = f'127.0.0.1:{port}'
    db_file = base / 'temporal.db'
    pid_file = base / 'temporal.pid.json'
    log_file = base / 'temporal.log'

    info = server_up(
        repo_root=base,
        db_path=db_file,
        address=address,
        ui_port=ui_port,
        pid_path=pid_file,
        log_path=log_file,
        wait_timeout=20.0,
    )
    assert info['reachable'] is True
    try:
        yield {
            'base': base,
            'address': address,
            'ui_port': ui_port,
            'db_file': db_file,
            'pid_file': pid_file,
            'log_file': log_file,
        }
    finally:
        server_down(repo_root=base, pid_path=pid_file, timeout=10.0)


def test_temporal_check1_live_heartbeat_and_check2_request_stop(temporal_server, tmp_path):
    """Spike Checks 1 & 2: live heartbeat details visible; request_stop pauses at unit boundary."""
    db_path = tmp_path / 'state.db'
    u1_done = tmp_path / 'u1_done.txt'
    u2_ran = tmp_path / 'u2_ran.txt'
    u1_started = tmp_path / 'u1_started.txt'

    u1_script = (
        f'open({str(u1_started)!r}, "w").write("started")\n'
        'import time\n'
        'for i in range(6):\n'
        '    print(f"tick {i}", flush=True)\n'
        '    time.sleep(0.25)\n'
        f'open({str(u1_done)!r}, "w").write("clean_finish")\n'
    )
    u2_script = f'open({str(u2_ran)!r}, "w").write("should_not_run")\n'

    async def _run():
        client = await connect_client(temporal_server['address'])
        tq = f'alforce-test-{_free_port()}'
        executor = ThreadPoolExecutor(max_workers=4)
        worker = Worker(
            client,
            task_queue=tq,
            workflows=[_TestTwoUnitWorkflow],
            activities=[_act_subproc_unit],
            activity_executor=executor,
            max_heartbeat_throttle_interval=timedelta(seconds=0.5),
        )
        async with worker:
            wf_id = f'test-hb-stop-{time.monotonic_ns()}'
            handle = await start_workflow(
                client,
                _TestTwoUnitWorkflow.run,
                _TwoUnitWfInput(
                    db_path=str(db_path),
                    repo_root='',
                    u1_key='u1:hb_stop',
                    u1_script=u1_script,
                    u2_key='u2:hb_stop',
                    u2_script=u2_script,
                ),
                workflow_id=wf_id,
                task_queue=tq,
            )

            # Wait for u1 subprocess to start, then poll describe() for live heartbeat details.
            await _async_wait_for_file(u1_started, timeout=5.0)
            hb_seen = None
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                desc = await handle.describe()
                if desc.raw_description.pending_activities:
                    pa = desc.raw_description.pending_activities[0]
                    if pa.heartbeat_details.payloads:
                        hb_seen = json.loads(pa.heartbeat_details.payloads[0].data.decode('utf-8'))
                        break
                await asyncio.sleep(0.1)

            assert hb_seen is not None, 'expected live heartbeat details on pending activity'
            assert hb_seen['unit_key'] == 'u1:hb_stop'
            assert 'pgid' in hb_seen

            # Check 2: send cooperative request_stop while u1 is running.
            await signal_stop(client, wf_id, reason='unit test stop')
            res = await handle.result()
            assert res['status'] == PAUSED

        executor.shutdown(wait=False)

    asyncio.run(_run())

    # u1 subprocess MUST have completed cleanly (not killed); u2 MUST NOT have run.
    assert u1_done.read_text(encoding='utf-8') == 'clean_finish'
    assert not u2_ran.exists()
    with Store(db_path) as s:
        assert s.units.get('u1:hb_stop')['status'] == UnitStatus.COMPLETED.value
        assert s.units.get('u2:hb_stop') is None


def test_temporal_check3_idempotent_skip_and_server_persistence(tmp_path):
    """Spike Check 3 + server restart: 0 duplicate runs of completed unit; temporal.db persists."""
    base = tmp_path / 'srv'
    base.mkdir()
    port = _free_port()
    ui_port = _free_port()
    address = f'127.0.0.1:{port}'
    temporal_db = base / 'temporal.db'
    pid_file = base / 'temporal.pid.json'
    log_file = base / 'temporal.log'
    state_db = tmp_path / 'state.db'
    counter_file = tmp_path / 'counter.txt'
    wf_id_1 = f'test-idem-1-{time.monotonic_ns()}'

    try:
        server_up(
            repo_root=base,
            db_path=temporal_db,
            address=address,
            ui_port=ui_port,
            pid_path=pid_file,
            log_path=log_file,
            wait_timeout=20.0,
        )

        # Pre-complete u1 in state.db (simulating crash/pause after u1).
        with Store(state_db) as s:
            s.units.finish('u1:idem', status=UnitStatus.COMPLETED.value, result={'count': 1})
        counter_file.write_text('1', encoding='utf-8')

        async def _run_first():
            client = await connect_client(address)
            tq = f'alforce-idem-{_free_port()}'
            executor = ThreadPoolExecutor(max_workers=2)
            worker = Worker(
                client,
                task_queue=tq,
                workflows=[_TestIdemWorkflow],
                activities=[_act_counter_unit],
                activity_executor=executor,
            )
            async with worker:
                handle = await start_workflow(
                    client,
                    _TestIdemWorkflow.run,
                    _IdemWfInput(str(state_db), 'u1:idem', 'u2:idem', str(counter_file)),
                    workflow_id=wf_id_1,
                    task_queue=tq,
                )
                res = await handle.result()
                assert res == {'status': COMPLETED, 'u1_skipped': True, 'u2_skipped': False}
            executor.shutdown(wait=False)

        asyncio.run(_run_first())
        # u1 was skipped (0 duplicate runs), u2 ran once -> counter == 2.
        assert counter_file.read_text(encoding='utf-8') == '2'

        # Restart dev server on the same temporal.db and verify history persists.
        assert server_down(repo_root=base, pid_path=pid_file, timeout=10.0) is True
        st_down = server_status(repo_root=base, address=address, pid_path=pid_file)
        assert st_down['reachable'] is False

        server_up(
            repo_root=base,
            db_path=temporal_db,
            address=address,
            ui_port=ui_port,
            pid_path=pid_file,
            log_path=log_file,
            wait_timeout=20.0,
        )

        async def _verify_persisted():
            client = await connect_client(address)
            handle = client.get_workflow_handle(wf_id_1)
            desc = await handle.describe()
            assert desc.id == wf_id_1
            assert (await handle.result())['status'] == COMPLETED

        asyncio.run(_verify_persisted())
    finally:
        server_down(repo_root=base, pid_path=pid_file, timeout=10.0)


def test_temporal_check4_abort_cancels_kills_group_and_preserves_unowned_changes(
    temporal_server, tmp_path
):
    """Spike Check 4: abort kills child+grandchild and salvages unowned changes."""
    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    db_path = tmp_path / 'state.db'
    pids_file = tmp_path / 'abort_pids.json'

    u1_script = (
        'import json, os, subprocess, sys, time\n'
        f'open({str(repo / "tracked.txt")!r}, "w").write("dirty-by-agent\\n")\n'
        'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
        f'open({str(pids_file)!r}, "w").write(json.dumps({{"child": os.getpid(), "grandchild": gc.pid}}))\n'
        'print("running", flush=True)\n'
        'time.sleep(60)\n'
    )

    async def _run():
        client = await connect_client(temporal_server['address'])
        tq = f'alforce-abort-{_free_port()}'
        executor = ThreadPoolExecutor(max_workers=2)
        worker = Worker(
            client,
            task_queue=tq,
            workflows=[_TestTwoUnitWorkflow],
            activities=[_act_subproc_unit],
            activity_executor=executor,
            max_heartbeat_throttle_interval=timedelta(seconds=0.5),
        )
        async with worker:
            wf_id = f'test-abort-{time.monotonic_ns()}'
            handle = await start_workflow(
                client,
                _TestTwoUnitWorkflow.run,
                _TwoUnitWfInput(
                    db_path=str(db_path),
                    repo_root=str(repo),
                    u1_key='u1:abort_case',
                    u1_script=u1_script,
                    u2_key='u2:abort_case',
                    u2_script='pass',
                ),
                workflow_id=wf_id,
                task_queue=tq,
            )
            await _async_wait_for_file(pids_file, timeout=5.0)
            await signal_abort(client, wf_id, reason='unit test abort')
            res = await handle.result()
            assert res['status'] == ABORTED
        executor.shutdown(wait=False)

    asyncio.run(_run())

    pids = json.loads(pids_file.read_text(encoding='utf-8'))
    assert _wait_dead(pids['child'], timeout=5.0), f"child {pids['child']} leaked"
    assert _wait_dead(pids['grandchild'], timeout=5.0), f"grandchild {pids['grandchild']} leaked"

    # Unknown unit kinds have no ownership baseline: salvage without discarding edits.
    salvage_files = list((repo / '.alforce' / 'salvage').glob('u1_abort_case-*.patch'))
    assert len(salvage_files) == 1
    assert 'dirty-by-agent' in salvage_files[0].read_text(encoding='utf-8')
    assert (repo / 'tracked.txt').read_text(encoding='utf-8') == 'dirty-by-agent\n'

    with Store(db_path) as s:
        row = s.units.get('u1:abort_case')
        assert row is not None
        assert row['status'] == UnitStatus.ABORTED.value
        assert row['agent_pgid'] is None


def test_temporal_check5_u_reconcile_crash_activity(temporal_server, tmp_path):
    """Spike Check 5: u_reconcile_crash kills orphan pgid, salvages dirty tree, backfills trailer."""
    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    db_path = tmp_path / 'state.db'

    # (c) Commit with ALForce-Unit trailer whose DB row is missing.
    (repo / 'tracked.txt').write_text('committed-work\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', 'tracked.txt'], check=True)
    commit_msg = append_unit_trailer('feat: unit committed before crash', 'u_tdd_verify:gap_42:1')
    subprocess.run(['git', '-C', str(repo), 'commit', '-q', '-m', commit_msg], check=True)
    head_sha = subprocess.run(
        ['git', '-C', str(repo), 'rev-parse', 'HEAD'],
        capture_output=True, text=True, check=True,
    ).stdout.strip()

    # (b) Dirty tracked file left behind by crashed worker.
    (repo / 'tracked.txt').write_text('dirty-after-crash\n', encoding='utf-8')

    # (a) Orphan process group recorded as RUNNING in state.db.
    orphan = subprocess.Popen(
        [sys.executable, '-c', 'import time; time.sleep(60)'],
        start_new_session=True,
    )
    orphan_pgid = os.getpgid(orphan.pid)
    assert pgid_is_alive(orphan_pgid)

    try:
        with Store(db_path) as s:
            s.units.start(
                'u_tdd_fix:gap_99:1',
                workflow_id='wf-crashed',
                run_id='run-crashed',
                kind='tdd_fix',
                agent_pgid=orphan_pgid,
                started='2026-12-14 09:50:00',
            )
            s.events.emit(
                'unit.heartbeat',
                {'elapsed_s': 540.0},
                run_id='run-crashed',
                workflow_id='wf-crashed',
                unit_key='u_tdd_fix:gap_99:1',
                ts='2026-12-14 09:59:00',
            )

        async def _run():
            client = await connect_client(temporal_server['address'])
            tq = f'alforce-rec-{_free_port()}'
            executor = ThreadPoolExecutor(max_workers=2)
            worker = Worker(
                client,
                task_queue=tq,
                workflows=[_TestReconcileWorkflow],
                activities=[u_reconcile_crash],
                activity_executor=executor,
            )
            async with worker:
                handle = await start_workflow(
                    client,
                    _TestReconcileWorkflow.run,
                    ReconcileCrashInput(
                        repo_root=str(repo),
                        db_path=str(db_path),
                        grace_s=1.0,
                    ),
                    workflow_id=f'test-reconcile-{time.monotonic_ns()}',
                    task_queue=tq,
                )
                return await handle.result()
            executor.shutdown(wait=False)

        summary = asyncio.run(_run())
        # Reap zombie in parent process (our test spawned orphan).
        try:
            orphan.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            pass

        assert orphan_pgid in summary['killed_pgids']
        assert 'u_tdd_fix:gap_99:1' in summary['aborted_units']
        assert 'u_tdd_verify:gap_42:1' in summary['backfilled_units']
        assert summary['salvage_patch']
        assert not pgid_is_alive(orphan_pgid)

        # Legacy orphan has no baseline: salvage the patch and preserve its worktree.
        patch_p = Path(summary['salvage_patch'])
        assert patch_p.is_file()
        assert 'dirty-after-crash' in patch_p.read_text(encoding='utf-8')
        assert (repo / 'tracked.txt').read_text(encoding='utf-8') == 'dirty-after-crash\n'

        # DB reflects both the crashed orphan unit (at last event ts) and backfilled unit.
        with Store(db_path) as s:
            crashed = s.units.get('u_tdd_fix:gap_99:1')
            assert crashed['status'] == UnitStatus.CRASHED.value
            assert crashed['finished'] == '2026-12-14 09:59:00'
            assert crashed['agent_pgid'] is None

            backfilled = s.units.get('u_tdd_verify:gap_42:1')
            assert backfilled['status'] == UnitStatus.COMPLETED.value
            assert backfilled['git_commit'] == head_sha

        # Dry-run on clean repo reports nothing to do.
        dry = reconcile_crash(repo, db_path, dry_run=True)
        assert dry['killed_pgids'] == []
        assert dry['backfilled_units'] == []
        assert dry['salvage_patch'] == ''
    finally:
        if orphan.poll() is None:
            orphan.kill()
            orphan.wait(timeout=2.0)


def test_reconcile_crash_derives_db_path_from_repo_root(tmp_path, monkeypatch):
    """reconcile_crash(tmp_repo, db_path=None) must isolate to tmp_repo/.alforce/state.db."""
    from edd import store as store_mod

    repo = tmp_path / 'isolated_repo'
    repo.mkdir()
    _init_git_repo(repo)
    opened: list[Path] = []
    orig_store = store_mod.Store

    def spy_store(path=None):
        opened.append(Path(path).resolve() if path is not None else store_mod.default_db_path())
        return orig_store(path)

    monkeypatch.setattr(store_mod, 'Store', spy_store)
    reconcile_crash(repo, None, dry_run=True)

    expected = (repo / '.alforce' / 'state.db').resolve()
    assert opened == [expected]
    assert expected != store_mod.default_db_path()
