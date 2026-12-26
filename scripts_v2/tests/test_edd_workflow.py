"""Comprehensive tests for P6 fine-grained 16-unit ``EddWorkflow`` + ``FixWorkflow`` child.

Covers:
1. Happy-path setup -> baseline -> 2 stems (PASS) -> ``continue_as_new`` per stem ->
   ``u_edd_summary`` (``COMPLETED``, exit 0), plus ``origin_fingerprint`` independence
   from ``src_tree_hash`` and ``_pipeline_done`` sentinel enforcement.
2. Per-stem failure -> ``u_stem_record_fail`` -> ``FixWorkflow`` child ->
   ``u_stem_finalize_fail`` retry -> PASS (C6 split verification).
3. Phase ① ``F2C_FAIL`` scan (``u_f2c_scan_pending``) -> ``FixWorkflow`` child ->
   ``u_f2c_check_fatal`` (both repair-succeeds and fatal-abort paths).
4. Phase ② ``full_cpp_sweep`` (``u_sweep_build_all_cpp``) uses an IN-MEMORY all-PASS
   overlay and NEVER mutates ``state.db``'s ``stems`` table (C8), even when sweep
   fails or aborts mid-build.
5. Graceful ``request_stop`` between ``u_stem_build`` & ``u_stem_bench_classify`` and
   during ``FixWorkflow`` child -> ``PAUSED`` (``exit_code=76``); ``agent_failed`` ->
   fail-fast (``exit_code=75``).
6. ``continue_as_new`` preserves ``n_processed`` and respects ``--advance N``.
7. ``edd_loop.py --temporal`` exit-code mapping (0 / 1 / 75 / 76), ``cli.py``
   ``run edd`` / ``resume edd`` wiring, and ``worker.py`` registration.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from temporalio import activity, workflow
from temporalio.common import RetryPolicy
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import edd_loop  # noqa: E402
from alcorpora.verify import reference as bench  # noqa: E402
from edd import builder_seam  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import reconcile as reconcile_mod  # noqa: E402
from edd import state as st  # noqa: E402
from edd.store import Store  # noqa: E402
from orch.cli import _build_edd_input, _resolve_workflow_name, build_parser  # noqa: E402
from orch.client import (  # noqa: E402
    connect_client,
    signal_stop,
    start_workflow,
)
from orch.edd_activities import (  # noqa: E402
    EDD_ACTIVITIES,
    u_edd_ensure_origin,
    u_sweep_build_all_cpp,
)
from orch.edd_types import (  # noqa: E402
    EddEnsureOriginInput,
    EddWorkflowInput,
    EddWorkflowResult,
    SweepBuildInput,
)
from orch.edd_workflow import AGENT_EXIT_CODE, PAUSE_EXIT_CODE, EddWorkflow  # noqa: E402
from orch.fix_types import FixWorkflowInput, FixWorkflowResult  # noqa: E402
from orch.signals import (  # noqa: E402
    SIGNAL_ABORT,
    SIGNAL_REQUEST_STOP,
    AbortPayload,
    StopPayload,
    WorkflowStatus,
)
from orch.unit import u_reconcile_crash, u_wf_lifecycle  # noqa: E402
from orch.worker import default_activities, default_workflows  # noqa: E402
from util import check_tree_monotonic  # noqa: E402


# ── Helpers & Fixtures ───────────────────────────────────────────────────

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _clean_git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ['git', '-C', str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=_clean_git_env(),
    )


def _init_edd_repo(
    repo: Path,
    stems: list[str] | None = None,
) -> tuple[Path, Path, Path]:
    """Create a minimal git repo + synthetic corpus config + protocol for EDD tests."""
    stems = stems or ['sub/a.f', 'sub/b.f']
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Tester')

    src_file = repo / 'src' / 'passes' / 'a.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('x = 1\n', encoding='utf-8')

    # Synthetic corpus sources + protocol
    corpus_src = repo / 'corpus_src'
    compilation = []
    for key in stems:
        sub, fname = key.split('/', 1)
        f = corpus_src / sub / fname
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f'      SUBROUTINE {Path(fname).stem.upper()}\n      END\n', encoding='utf-8')
        compilation.append({
            'file': f'${{TREE}}/{sub}/{fname}',
            'output': f'{sub}/{Path(fname).stem}.o',
            'directory': '${TREE}',
            'arguments': ['gfortran', '-c', f'${{TREE}}/{sub}/{fname}', '-o', f'{sub}/{Path(fname).stem}.o'],
            'language': 'Fortran',
        })

    target_dir = repo / 'build_demo'
    proto = repo / 'protocol_fortran.json'
    proto.write_text(
        json.dumps({
            'protocol_version': 1,
            'compilation': compilation,
            'generated_inputs': [],
            'products': [{'output': '${TREE}/bin/demo', 'kind': 'exe', 'objects': []}],
        }),
        encoding='utf-8',
    )

    corpus_cfg = repo / 'demo_corpus.json'
    corpus_cfg.write_text(
        json.dumps({
            'name': 'demo',
            'target_dir': str(target_dir),
            'tree_root': str(corpus_src),
            'protocol': str(proto),
        }),
        encoding='utf-8',
    )

    (repo / '.gitignore').write_text(
        'build_*/\n.alforce/\ncorpus_src/\ndemo_corpus.json\nprotocol_fortran.json\n',
        encoding='utf-8',
    )

    _git(repo, 'add', '.gitignore', 'src/')
    _git(repo, 'commit', '-qm', 'base')
    db_path = repo / '.alforce' / 'state.db'
    return repo, corpus_cfg, db_path


class _FakeBuilder:
    """In-memory synthetic builder recording every _build_mixed / _build_fort call."""

    BINARY_NAME = 'demo'

    def __init__(self, *, on_build_mixed: Any = None, on_build_fort: Any = None):
        self.mixed_calls: list[dict[str, str]] = []
        self.fort_calls: int = 0
        self._on_build_mixed = on_build_mixed
        self._on_build_fort = on_build_fort

    def _get_flags(self, mode: str) -> tuple[list[str], list[str]]:
        return ['-O0'], ['-O0']

    def _setup_build_dir(self, build_dir: Path, cpp_candidates_dir: Path | None = None) -> None:
        build_dir.mkdir(parents=True, exist_ok=True)
        (build_dir / 'sub').mkdir(parents=True, exist_ok=True)

    def _build_fort(self, build_dir: Path, jobs: int, fflags: Any, clean: bool = False) -> tuple[bool, str]:
        self.fort_calls += 1
        if self._on_build_fort is not None:
            return self._on_build_fort(build_dir)
        (build_dir / 'bin').mkdir(parents=True, exist_ok=True)
        (build_dir / 'bin' / self.BINARY_NAME).write_text('bin', encoding='utf-8')
        return True, 'fort build ok\n'

    def _build_mixed(
        self,
        build_dir: Path,
        state: dict[str, Any],
        jobs: int,
        fflags: Any,
        cxxflags: Any,
        clean: bool = False,
        incremental: bool = False,
        cpp_candidates_dir: Path | None = None,
        prev_converted: Any = None,
    ) -> tuple[bool, str]:
        snap = dict(state.get('stem_status', {}))
        self.mixed_calls.append(snap)
        if self._on_build_mixed is not None:
            return self._on_build_mixed(build_dir, snap)
        (build_dir / 'bin').mkdir(parents=True, exist_ok=True)
        (build_dir / 'bin' / self.BINARY_NAME).write_text('bin', encoding='utf-8')
        return True, 'mixed build ok\n'


def _materialize_cpp_candidates(target_dir: Path, stems: list[str], *, exclude: set[str] = frozenset()) -> None:
    cand = target_dir / 'cpp_candidates'
    cand.mkdir(parents=True, exist_ok=True)
    for key in stems:
        if key in exclude:
            continue
        sub, fname = key.split('/', 1)
        cpp = cand / sub / f'{Path(fname).stem}.cpp'
        cpp.parent.mkdir(parents=True, exist_ok=True)
        cpp.write_text(f'// generated {key}\n', encoding='utf-8')
    (cand / '_pipeline_done').write_text('done\n', encoding='utf-8')


_FIX_HOOK_HANDLER: Any = None


@activity.defn(name='u_test_fix_hook')
def _u_test_fix_hook(inp: FixWorkflowInput) -> FixWorkflowResult:
    assert _FIX_HOOK_HANDLER is not None
    return _FIX_HOOK_HANDLER(inp)


@workflow.defn(name='FixWorkflow', sandboxed=False)
class _StubFixWorkflow:
    """Module-level sandbox-safe stub ``FixWorkflow`` child for EddWorkflow tests."""

    def __init__(self) -> None:
        self._stopped = False
        self._aborted = False

    @workflow.signal(name=SIGNAL_REQUEST_STOP)
    def request_stop(self, payload: StopPayload | None = None) -> None:
        self._stopped = True

    @workflow.signal(name=SIGNAL_ABORT)
    def abort(self, payload: AbortPayload | None = None) -> None:
        self._aborted = True

    @workflow.run
    async def run(self, inp: FixWorkflowInput) -> FixWorkflowResult:
        res = await workflow.execute_activity(
            'u_test_fix_hook',
            inp,
            result_type=FixWorkflowResult,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=1),
        )
        if self._aborted:
            return FixWorkflowResult(
                status=WorkflowStatus.ABORTED.value,
                fix_outcome='aborted',
                exit_code=1,
            )
        if self._stopped:
            return FixWorkflowResult(
                status=WorkflowStatus.PAUSED.value,
                fix_outcome='paused',
                exit_code=PAUSE_EXIT_CODE,
            )
        return res


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


@pytest.fixture(scope='module')
def temporal_server():
    """Start one SQLite-backed Temporal dev server under /tmp/lane-i/ for the module."""
    base = Path('/tmp/lane-i') / f'edd-wf-srv-{os.getpid()}'
    base.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    ui_port = _free_port()
    address = f'127.0.0.1:{port}'
    from temporal_test_server import temporal_test_server

    with temporal_test_server(base, address, ui_port):
        yield address


async def _run_edd_wf(
    address: str,
    wf_input: EddWorkflowInput,
    *,
    wf_id: str,
    task_queue: str,
    workflows: list[type] | None = None,
    activities: list[Any] | None = None,
    on_started: Any = None,
) -> EddWorkflowResult:
    client = await connect_client(address)
    executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix='edd-test')
    wf_list = workflows if workflows is not None else [EddWorkflow]
    act_list = (
        activities
        if activities is not None
        else [u_reconcile_crash, u_wf_lifecycle, *EDD_ACTIVITIES, _u_test_fix_hook]
    )
    worker = Worker(
        client,
        task_queue=task_queue,
        workflows=wf_list,
        activities=act_list,
        activity_executor=executor,
    )
    async with worker:
        handle = await start_workflow(
            client,
            EddWorkflow.run,
            wf_input,
            workflow_id=wf_id,
            task_queue=task_queue,
        )
        if on_started is not None:
            await on_started(client, handle)
        result = await handle.result()
    executor.shutdown(wait=False)
    db_candidate = (
        Path(wf_input.db_path)
        if wf_input.db_path
        else (Path(wf_input.repo_root) / '.alforce' / 'state.db' if wf_input.repo_root else None)
    )
    if db_candidate is not None and db_candidate.is_file():
        assert check_tree_monotonic.check_db(db_candidate) == []
    return result


# ── 1. Happy path: setup -> baseline -> 2 stems PASS -> continue_as_new -> summary

def test_edd_workflow_happy_path_two_stems_and_continue_as_new(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    builder = _FakeBuilder()

    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 2\nFAIL: 0\n', True),
    )

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
        runtime_mode='stem',
        keep_going=True,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-happy-{os.getpid()}',
            task_queue=f'tq-edd-happy-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.n_processed == 2

    with Store(db_path) as s:
        corpus_row = s.corpus.get('demo')
        assert corpus_row is not None
        assert corpus_row['origin_ok'] is True
        assert corpus_row['origin_fingerprint'] != ''
        final_stems = s.stems.get_all('demo')
        assert final_stems == {'sub/a.f': st.STATE_PASS, 'sub/b.f': st.STATE_PASS}
        origin_rows = s.conn.execute(
            "SELECT stage FROM units WHERE kind = 'u_edd_ensure_origin' AND corpus = 'demo'"
        ).fetchall()
        assert origin_rows and all(r['stage'] == 'setup' for r in origin_rows)

    # Verify origin_fingerprint does NOT change when src/ changes (Plan §2.1)
    (repo / 'src' / 'passes' / 'a.py').write_text('x = 2\n', encoding='utf-8')
    _git(repo, 'add', 'src/passes/a.py')
    _git(repo, 'commit', '-qm', 'touch src')
    orig_calls = {'n': 0}
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (orig_calls.__setitem__('n', orig_calls['n'] + 1) or True),
    )
    orig2 = u_edd_ensure_origin(
        EddEnsureOriginInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
        )
    )
    assert orig2.ok is True
    assert orig2.skipped is True
    assert orig_calls['n'] == 0
    assert (target_dir / 'cpp_candidates' / '_pipeline_done').exists()


# ── 2. Per-stem failure -> u_stem_record_fail -> FixWorkflow child -> retry -> PASS (C6)

def test_edd_workflow_stem_fail_fix_child_retry_then_pass(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    builder = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )

    # First stem bench returns DIFF; after FixWorkflow returns 'retry' and re-marks WIP,
    # second stem bench returns PASS.
    bench_calls = {'n': 0}

    def _bench_suite(*a, **k):
        bench_calls['n'] += 1
        # Call 1 = baseline (PASS), Call 2 = stem sub/a.f attempt 1 (DIFF), Call 3 = attempt 2 (PASS)
        if bench_calls['n'] == 2:
            return ('FAIL case1 DIFF\n', False)
        return ('PASS: 1\nFAIL: 0\n', True)

    monkeypatch.setattr(bench, 'run_benchmark_suite', _bench_suite)

    fix_invocations: list[tuple[str, str, bool, int]] = []

    def _fix_handler(inp: FixWorkflowInput) -> FixWorkflowResult:
        fix_invocations.append((inp.key, inp.fail_status, inp.baseline, inp.fix_round))
        # Simulate FixWorkflow landing WIP so next continue_as_new retries sub/a.f
        with Store(Path(inp.db_path)) as s:
            stems_now = s.stems.get_all(inp.corpus)
            assert stems_now[inp.key] == st.STATE_DIFF
            stems_now[inp.key] = st.STATE_WIP
            s.stems.replace_all(inp.corpus, stems_now)
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='retry',
            exit_code=0,
        )

    global _FIX_HOOK_HANDLER
    _FIX_HOOK_HANDLER = _fix_handler

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
        runtime_mode='stem',
        fix=True,
        keep_going=True,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-fix-retry-{os.getpid()}',
            task_queue=f'tq-edd-fix-retry-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert fix_invocations == [('sub/a.f', st.STATE_DIFF, False, 1)]
    with Store(db_path) as s:
        assert s.stems.get_all('demo') == {'sub/a.f': st.STATE_PASS}


# ── 3. Phase 1: F2C_FAIL scan -> FixWorkflow child -> u_f2c_check_fatal

def test_edd_workflow_phase1_f2c_fail_repair_and_fatal_gate(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    builder = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 1\nFAIL: 0\n', True),
    )

    # Conversion initially leaves sub/a.f unconverted (F2C_FAIL) and writes pipeline.log
    def _conv(ctx, reset=False):
        _materialize_cpp_candidates(ctx.target_dir, stems, exclude={'sub/a.f'})
        (ctx.target_dir / 'pipeline.log').write_text(
            '[FAIL] sub/a.cpp — generator error: unsupported syntax\n',
            encoding='utf-8',
        )
        st.save_state(
            ctx.state_path,
            {'sub/a.f': st.STATE_F2C_FAIL, 'sub/b.f': st.STATE_TODO},
        )
        return True

    monkeypatch.setattr(reconcile_mod, 'ensure_current', _conv)

    f2c_fixed: list[str] = []

    def _fix_f2c(inp: FixWorkflowInput) -> FixWorkflowResult:
        f2c_fixed.append(f'{inp.key}:{inp.fail_status}')
        # Produce sub/a.cpp and clear F2C_FAIL in Store (as reconvert does)
        _materialize_cpp_candidates(target_dir, stems)
        (target_dir / 'pipeline.log').write_text('', encoding='utf-8')
        with Store(Path(inp.db_path)) as s:
            stems_now = s.stems.get_all(inp.corpus)
            stems_now[inp.key] = st.STATE_TODO
            s.stems.replace_all(inp.corpus, stems_now)
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='done',
            exit_code=0,
        )

    global _FIX_HOOK_HANDLER
    _FIX_HOOK_HANDLER = _fix_f2c

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='resume',
        runtime_mode='stem',
        fix=True,
        keep_going=True,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-phase1-ok-{os.getpid()}',
            task_queue=f'tq-edd-phase1-ok-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert f2c_fixed == ['sub/a.f:F2C_FAIL']

    # Now verify fatal gate aborts when F2C_FAIL remains unconverted (fix=False)
    repo2, cfg2, db2 = _init_edd_repo(tmp_path / 'repo2', stems=stems)
    wf_input2 = EddWorkflowInput(
        config_path=str(cfg2),
        repo_root=str(repo2),
        db_path=str(db2),
        corpus='demo2',
        action='resume',
        fix=False,
    )
    res2 = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input2,
            wf_id=f'edd-phase1-fatal-{os.getpid()}',
            task_queue=f'tq-edd-phase1-fatal-{os.getpid()}',
        )
    )
    assert res2.status == WorkflowStatus.FAILED.value
    assert res2.exit_code == 1
    assert 'F2C_FAIL' in res2.reason or 'f2c' in res2.reason.lower()


# ── 4. Phase 2: full_cpp_sweep in-memory all-PASS overlay NEVER mutates state.db (C8)

def test_phase2_sweep_in_memory_overlay_never_mutates_store_stems(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)

    # Seed real stems in Store: sub/a.f=TODO, sub/b.f=DIFF
    initial_stems = {'sub/a.f': st.STATE_TODO, 'sub/b.f': st.STATE_DIFF}
    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', initial_stems)

    observed_during_build: dict[str, Any] = {}

    def _fail_mid_build(_build_dir: Path, passed_overlay: dict[str, str]):
        # Verify builder received ALL-PASS in-memory overlay...
        observed_during_build['overlay'] = dict(passed_overlay)
        # ...WHILE state.db stems table is STILL completely untouched!
        with Store(db_path) as s_check:
            observed_during_build['db_during_build'] = dict(s_check.stems.get_all('demo'))
        return False, 'sub/a.cpp:10:5: error: synthetic compile error\n'

    builder = _FakeBuilder(on_build_mixed=_fail_mid_build)
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda *a, **k: False)

    sb_res = u_sweep_build_all_cpp(
        SweepBuildInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            round_no=1,
        )
    )

    assert sb_res.enabled is True
    assert sb_res.build_ok is False
    assert sb_res.fail_status == st.STATE_BUILD
    assert observed_during_build['overlay'] == {
        'sub/a.f': st.STATE_PASS,
        'sub/b.f': st.STATE_PASS,
    }
    assert observed_during_build['db_during_build'] == initial_stems
    with Store(db_path) as s_after:
        assert s_after.stems.get_all('demo') == initial_stems
    # No legacy backup file created
    assert not (target_dir / 'f2c_state.sweep_backup.json').exists()


# ── 5. Graceful request_stop between build & bench, during FixWorkflow, and agent_failed

def test_edd_workflow_graceful_stop_between_build_and_bench_and_agent_failed(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    build_entered = threading.Event()
    allow_build_finish = threading.Event()

    def _slow_mixed_build(build_dir: Path, snap: dict[str, str]):
        build_entered.set()
        allow_build_finish.wait(timeout=10.0)
        (build_dir / 'bin').mkdir(parents=True, exist_ok=True)
        (build_dir / 'bin' / 'demo').write_text('bin', encoding='utf-8')
        return True, 'ok\n'

    builder = _FakeBuilder(on_build_mixed=_slow_mixed_build)
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )
    bench_ran = {'n': 0}

    def _track_bench(*a, **k):
        bench_ran['n'] += 1
        return ('PASS: 1\nFAIL: 0\n', True)

    monkeypatch.setattr(bench, 'run_benchmark_suite', _track_bench)

    # Pre-seed sub/a.f as WIP so EddWorkflow enters per-stem branch immediately (no baseline).
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)
    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': st.STATE_WIP, 'sub/b.f': st.STATE_TODO})

    wf_id = f'edd-stop-mid-{os.getpid()}'

    async def _send_stop_during_build(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: build_entered.wait(timeout=15.0))
        await signal_stop(client, wf_id, reason='stop between build and bench')
        allow_build_finish.set()

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='resume',
        runtime_mode='stem',
        keep_going=True,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=wf_id,
            task_queue=f'tq-edd-stop-{os.getpid()}',
            on_started=_send_stop_during_build,
        )
    )

    assert res.status == WorkflowStatus.PAUSED.value
    assert res.exit_code == PAUSE_EXIT_CODE
    # Build finished, then workflow stopped BEFORE u_stem_bench_classify ran!
    assert len(builder.mixed_calls) == 1
    assert bench_ran['n'] == 0

    # Test agent_failed fail-fast propagation (exit_code == 75)
    repo2, cfg2, db2 = _init_edd_repo(tmp_path / 'repo2', stems=['sub/a.f'])
    target2 = repo2 / 'build_demo'
    _materialize_cpp_candidates(target2, ['sub/a.f'])
    with Store(db2) as s:
        s.corpus.ensure('demo2', target_dir=str(target2))
        s.stems.replace_all('demo2', {'sub/a.f': st.STATE_WIP})

    builder2 = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder2)
    monkeypatch.setattr(bench, 'run_benchmark_suite', lambda *a, **k: ('FAIL case1 DIFF\n', False))

    def _agent_fail_fix(inp: FixWorkflowInput) -> FixWorkflowResult:
        return FixWorkflowResult(
            status=WorkflowStatus.FAILED.value,
            fix_outcome='agent_failed',
            exit_code=AGENT_EXIT_CODE,
            reason='synthetic agent crash',
        )

    global _FIX_HOOK_HANDLER
    _FIX_HOOK_HANDLER = _agent_fail_fix
    res2 = asyncio.run(
        _run_edd_wf(
            temporal_server,
            EddWorkflowInput(
                config_path=str(cfg2),
                repo_root=str(repo2),
                db_path=str(db2),
                corpus='demo2',
                action='resume',
                runtime_mode='stem',
                fix=True,
                keep_going=True,
            ),
            wf_id=f'edd-agent-fail-{os.getpid()}',
            task_queue=f'tq-edd-agent-fail-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
        )
    )
    assert res2.status == WorkflowStatus.FAILED.value
    assert res2.exit_code == AGENT_EXIT_CODE

    # Test request_stop forwarded into a running FixWorkflow child -> PAUSED (exit 76)
    repo3, cfg3, db3 = _init_edd_repo(tmp_path / 'repo3', stems=['sub/a.f'])
    target3 = repo3 / 'build_demo'
    _materialize_cpp_candidates(target3, ['sub/a.f'])
    with Store(db3) as s:
        s.corpus.ensure('demo3', target_dir=str(target3))
        s.stems.replace_all('demo3', {'sub/a.f': st.STATE_WIP})

    fix_entered = threading.Event()
    allow_fix_finish = threading.Event()

    def _slow_fix_for_stop(inp: FixWorkflowInput) -> FixWorkflowResult:
        fix_entered.set()
        allow_fix_finish.wait(timeout=10.0)
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='done',
            exit_code=0,
        )

    _FIX_HOOK_HANDLER = _slow_fix_for_stop
    wf_id3 = f'edd-stop-child-{os.getpid()}'

    async def _send_stop_during_fix(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: fix_entered.wait(timeout=15.0))
        await signal_stop(client, wf_id3, reason='stop during child FixWorkflow')
        allow_fix_finish.set()

    res3 = asyncio.run(
        _run_edd_wf(
            temporal_server,
            EddWorkflowInput(
                config_path=str(cfg3),
                repo_root=str(repo3),
                db_path=str(db3),
                corpus='demo3',
                action='resume',
                runtime_mode='stem',
                fix=True,
                keep_going=True,
            ),
            wf_id=wf_id3,
            task_queue=f'tq-edd-stop-child-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
            on_started=_send_stop_during_fix,
        )
    )
    assert res3.status == WorkflowStatus.PAUSED.value
    assert res3.exit_code == PAUSE_EXIT_CODE


# ── 6. continue_as_new preserves n_processed and respects --advance N

def test_edd_workflow_continue_as_new_preserves_n_processed_and_advance(
    temporal_server, tmp_path, monkeypatch
):
    stems = ['sub/a.f', 'sub/b.f', 'sub/c.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    builder = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 1\nFAIL: 0\n', True),
    )

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
        runtime_mode='stem',
        keep_going=True,
        advance=2,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-advance-{os.getpid()}',
            task_queue=f'tq-edd-advance-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.n_processed == 2

    with Store(db_path) as s:
        final_stems = s.stems.get_all('demo')
    n_pass = sum(1 for v in final_stems.values() if v == st.STATE_PASS)
    assert n_pass == 2


# ── 7. edd_loop.py --temporal exit codes, cli.py run/resume edd, worker registration

def test_worker_cli_and_edd_loop_temporal_wiring(tmp_path, monkeypatch):
    # Worker registration
    assert EddWorkflow in default_workflows()
    act_set = set(default_activities())
    for act in EDD_ACTIVITIES:
        assert act in act_set

    # CLI run edd / resume edd
    ap = build_parser()
    cfg_file = tmp_path / 'demo.json'
    cfg_file.write_text('{}', encoding='utf-8')
    run_args = ap.parse_args([
        'run', 'edd', '-c', str(cfg_file),
        '--action', 'reset', '--fix', '--keep-going', '--advance', '3', '--fresh',
    ])
    assert _resolve_workflow_name(run_args) == 'EddWorkflow'
    edd_inp = _build_edd_input(run_args, is_resume=False)
    assert edd_inp.action == 'reset'
    assert edd_inp.fix is True
    assert edd_inp.keep_going is True
    assert edd_inp.advance == 3
    assert edd_inp.fresh is True

    res_args = ap.parse_args(['resume', 'edd', '-c', str(cfg_file), '--fresh'])
    edd_res_inp = _build_edd_input(res_args, is_resume=True)
    assert edd_res_inp.fresh is False

    # edd_loop.py --temporal exit-code mapping (0 / 1 / 75 / 76)
    import orch.client as client_mod

    monkeypatch.setattr(edd_loop.config, 'resolve_corpus_config_path', lambda p: cfg_file)

    async def _fake_connect(*a, **k):
        return object()

    monkeypatch.setattr(client_mod, 'connect_client', _fake_connect)

    for expected_status, expected_code in [
        (WorkflowStatus.COMPLETED.value, 0),
        (WorkflowStatus.FAILED.value, 1),
        (WorkflowStatus.FAILED.value, AGENT_EXIT_CODE),
        (WorkflowStatus.PAUSED.value, PAUSE_EXIT_CODE),
    ]:
        class _FakeHandle:
            def __init__(self, st_val: str, code: int):
                self._st = st_val
                self._code = code

            async def result(self):
                return EddWorkflowResult(status=self._st, exit_code=self._code)

        async def _fake_start(*a, _st=expected_status, _code=expected_code, **k):
            return _FakeHandle(_st, _code)

        monkeypatch.setattr(client_mod, 'start_workflow', _fake_start)
        ns = SimpleNamespace(
            start='resume',
            config=str(cfg_file),
            mode='debug',
            agent='claude',
            strategy='overwrite',
            fix=False,
            keep_going=False,
            advance=None,
            fresh=False,
            dry_run=False,
            jobs=4,
            address='127.0.0.1:7233',
            namespace='default',
            task_queue='alforce',
            workflow_id='wf-1',
            db=None,
            repo_root=str(tmp_path),
            corpus='demo',
        )
        assert edd_loop.run_edd_workflow(ns) == expected_code


@pytest.mark.parametrize('outcome', ['done', 'stale'])
def test_edd_workflow_f2c_loop_rescans_immediately_after_reconvert(
    temporal_server, tmp_path, monkeypatch, outcome
):
    """When fixing the first F2C_FAIL stem triggers reconvert and clears the rest,
    EddWorkflow must break out and re-scan instead of looping on stale pending."""
    stems = ['sub/a.f', 'sub/b.f', 'sub/c.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    builder = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )

    convert_calls = 0

    def fake_ensure_current(ctx, reset=False):
        nonlocal convert_calls
        convert_calls += 1
        if convert_calls > 1:
            return False
        # First conversion leaves all 3 in F2C_FAIL; subsequent reconvert clears b & c.
        with Store(db_path) as s:
            _materialize_cpp_candidates(ctx.target_dir, stems, exclude=set(stems))
            (ctx.target_dir / 'pipeline.log').write_text(
                ''.join(
                    f'[FAIL] {Path(k).with_suffix(".cpp")} — generator error: synthetic\n'
                    for k in stems
                ),
                encoding='utf-8',
            )
            s.stems.replace_all(
                'demo', {k: st.STATE_F2C_FAIL for k in stems},
            )
        return True

    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_ensure_current)
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 1\nFAIL: 0\n', True),
    )

    fixed_keys: list[str] = []

    def _on_fix(inp: FixWorkflowInput) -> FixWorkflowResult:
        fixed_keys.append(inp.key)
        _materialize_cpp_candidates(repo / 'build_demo', stems)
        (repo / 'build_demo' / 'pipeline.log').write_text('', encoding='utf-8')
        if outcome == 'done':
            with Store(db_path) as s:
                s.stems.replace_all('demo', {k: st.STATE_TODO for k in stems})
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome=outcome,
            reconverted=outcome == 'done',
            exit_code=0,
        )

    monkeypatch.setattr(sys.modules[__name__], '_FIX_HOOK_HANDLER', _on_fix)

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
        runtime_mode='stem',
        fix=True,
        keep_going=True,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-rescan-{os.getpid()}',
            task_queue=f'tq-edd-rescan-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert fixed_keys == ['sub/a.f']



@pytest.mark.parametrize('kill_during_startup', [False, True])
def test_temporal_server_stops_when_owner_is_killed(tmp_path, kill_during_startup):
    """A killed pytest process cannot run fixture finalizers."""
    import select
    import time

    from orch.client import is_port_open, server_down

    base = tmp_path / 'killed-owner-server'
    address = f'127.0.0.1:{_free_port()}'
    ui_port = _free_port()
    owner_code = '''
import sys
import threading
from pathlib import Path
from temporal_test_server import temporal_test_server
with temporal_test_server(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])):
    print('ready', flush=True)
    threading.Event().wait()
'''
    env = dict(os.environ)
    env['PYTHONPATH'] = str(Path(__file__).resolve().parent)
    owner = subprocess.Popen(
        [sys.executable, '-c', owner_code, str(base), address, str(ui_port)],
        stdout=subprocess.PIPE, text=True, env=env,
    )
    try:
        assert owner.stdout is not None
        if kill_during_startup:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not (base / 'temporal.pid.json').exists():
                time.sleep(0.01)
            assert (base / 'temporal.pid.json').exists(), 'server startup timed out'
        else:
            assert select.select([owner.stdout], [], [], 30)[0], 'owner startup timed out'
            assert owner.stdout.readline().strip() == 'ready'
            assert is_port_open(address)
        owner.kill()
        owner.wait(timeout=5)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and base.exists():
            time.sleep(0.1)
        assert not is_port_open(address), 'orphan Temporal server remains reachable'
        assert not base.exists(), 'guardian did not finish cleanup'
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        if owner.stdout:
            owner.stdout.close()
        # Bound cleanup even when the regression assertion fails.
        server_down(repo_root=base, pid_path=base / 'temporal.pid.json', timeout=10)


def test_convert_candidates_returns_unit_key_on_run_and_skip(tmp_path, monkeypatch):
    from edd import reconcile as reconcile_mod
    from orch.edd_activities import u_convert_candidates
    from orch.edd_types import ConvertCandidatesInput

    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=['sub/a.f'])

    def _fake_ensure_current(ctx, **k):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('ok', encoding='utf-8')
        return True

    monkeypatch.setattr(reconcile_mod, 'ensure_current', _fake_ensure_current)
    inp = ConvertCandidatesInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
    )
    first = u_convert_candidates(inp)
    second = u_convert_candidates(inp)
    assert first.ok is True and first.unit_key.startswith('edd:convert:demo:')
    assert second.skipped is True and second.unit_key == first.unit_key


def test_convert_candidates_cache_hit_populates_fresh_db_stems_for_phase1_and_phase2(
    tmp_path, monkeypatch
):
    from orch.edd_activities import u_convert_candidates, u_f2c_check_fatal
    from orch.edd_types import ConvertCandidatesInput, F2cCheckFatalInput

    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    _materialize_cpp_candidates(repo / 'build_demo', stems)
    builder = _FakeBuilder()
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    # Simulate _pipeline_done cache hit: no new transpile, no f2c_state.json, fresh state.db.
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda ctx, **k: False)

    conv = u_convert_candidates(
        ConvertCandidatesInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            action='reset',
        )
    )
    assert conv.ok is True
    assert conv.converted is False

    with Store(db_path) as s:
        assert s.stems.get_all('demo') == {
            'sub/a.f': st.STATE_TODO,
            'sub/b.f': st.STATE_TODO,
        }

    fatal = u_f2c_check_fatal(
        F2cCheckFatalInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
        )
    )
    assert fatal.ok is True

    sweep = u_sweep_build_all_cpp(
        SweepBuildInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            round_no=1,
        )
    )
    assert sweep.enabled is True
    assert sweep.empty is False
    assert sweep.build_ok is True
    assert len(builder.mixed_calls) == 1

    with Store(db_path) as s:
        gates = {
            (r['stage'], r['outcome'])
            for r in s.conn.execute(
                "SELECT stage, outcome FROM units WHERE corpus='demo' AND kind='stage_gate'"
            ).fetchall()
        }
        assert gates == {('convert', 'ok'), ('build', 'ok')}


def test_edd_workflow_default_runtime_mode_bisect_completes(
    temporal_server, tmp_path, monkeypatch
):
    from orch.bisect_activities import BISECT_ACTIVITIES
    from orch.bisect_workflow import BisectWorkflow

    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    builder = _FakeBuilder()

    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 2\nFAIL: 0\n', True),
    )

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
    )
    assert wf_input.runtime_mode == 'bisect'

    wf_id = f'edd-default-bisect-{os.getpid()}'
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=wf_id,
            task_queue=f'tq-edd-bisect-ok-{os.getpid()}',
            workflows=[EddWorkflow, BisectWorkflow],
            activities=[u_reconcile_crash, u_wf_lifecycle, *EDD_ACTIVITIES, *BISECT_ACTIVITIES],
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0

    with Store(db_path) as s:
        assert s.stems.get_all('demo') == {
            'sub/a.f': st.STATE_PASS,
            'sub/b.f': st.STATE_PASS,
        }
        rt_gate = s.conn.execute(
            "SELECT outcome FROM units WHERE corpus='demo' AND kind='stage_gate' AND stage='runtime'"
        ).fetchall()
        assert rt_gate and all(r['outcome'] == 'ok' for r in rt_gate)
        bisect_rows = s.conn.execute(
            "SELECT kind, stage, parent_workflow_id FROM units WHERE corpus='demo' AND kind LIKE 'u_bisect_%'"
        ).fetchall()
        assert bisect_rows
        assert all(r['parent_workflow_id'] == wf_id for r in bisect_rows)
        assert all(r['stage'] == 'runtime' for r in bisect_rows)
        assert not any(r['kind'] == 'u_bisect_ensure_origin' for r in bisect_rows)
        stem_rows = s.conn.execute(
            "SELECT count(*) FROM units WHERE corpus='demo' AND kind='u_stem_build'"
        ).fetchone()[0]
        assert stem_rows == 0

    from textual.widgets import Tree
    from edd import projection, watch
    from util import check_tree_monotonic

    snap = projection.collect_snapshot(db_path, recent_units=200)
    tree_data = projection.build_workflow_tree_data(
        snap['recent_units'], active_keys=set(), corpora=snap['corpora'],
    )
    check_tree_monotonic.assert_tree_monotonic(tree_data)
    tree_widget: Tree = Tree('')
    watch._populate_workflow_tree(tree_widget, snap, lang='zh')
    check_tree_monotonic.assert_rendered_tree_monotonic(tree_widget)


def test_edd_workflow_bisect_mode_forwards_stop_signal(
    temporal_server, tmp_path, monkeypatch
):
    from orch.bisect_activities import BISECT_ACTIVITIES
    from orch.bisect_workflow import BisectWorkflow

    stems = ['sub/a.f', 'sub/b.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    builder = _FakeBuilder()
    bench_entered = threading.Event()
    allow_bench_finish = threading.Event()

    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        reconcile_mod,
        'ensure_current',
        lambda ctx, reset=False: (_materialize_cpp_candidates(ctx.target_dir, stems) or True),
    )

    def _blocking_bench(*a, **k):
        bench_entered.set()
        allow_bench_finish.wait(timeout=15.0)
        return ('FAIL: 1 DIFF\n', False)

    monkeypatch.setattr(bench, 'run_benchmark_suite', _blocking_bench)

    wf_id = f'edd-bisect-stop-{os.getpid()}'

    async def _send_stop_during_bisect(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: bench_entered.wait(timeout=15.0))
        await signal_stop(client, wf_id, reason='stop during embedded BisectWorkflow')
        allow_bench_finish.set()

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=wf_id,
            task_queue=f'tq-edd-bisect-stop-{os.getpid()}',
            workflows=[EddWorkflow, BisectWorkflow],
            activities=[u_reconcile_crash, u_wf_lifecycle, *EDD_ACTIVITIES, *BISECT_ACTIVITIES],
            on_started=_send_stop_during_bisect,
        )
    )

    assert res.status == WorkflowStatus.PAUSED.value
    assert res.exit_code == PAUSE_EXIT_CODE


def test_cli_edd_runtime_mode_defaults_to_bisect_and_accepts_stem(tmp_path: Path):
    cfg = tmp_path / 'f2c_demo.json'
    cfg.write_text('{"target_dir": "build_demo"}\n', encoding='utf-8')
    parser = build_parser()

    args_default = parser.parse_args(['run', 'edd', '-c', str(cfg)])
    inp_default = _build_edd_input(args_default, is_resume=False)
    assert inp_default.runtime_mode == 'bisect'

    args_stem = parser.parse_args(['run', 'edd', '-c', str(cfg), '--runtime-mode', 'stem'])
    inp_stem = _build_edd_input(args_stem, is_resume=False)
    assert inp_stem.runtime_mode == 'stem'


def test_edd_sweep_advances_fix_round_from_next_fix_round(
    temporal_server,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    import orch.edd_activities as edd_acts

    probe_db = tmp_path / 'probe.db'
    with Store(probe_db) as ps:
        assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 1
        ps.units.start('fix:finalize:demo:baseline/baseline:1', corpus='demo', kind='fix_finalize_stem')
        ps.units.finish('fix:finalize:demo:baseline/baseline:1', status='completed', outcome='ok')
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 2
    with Store(probe_db) as ps:
        ps.units.start('fix:finalize:demo:baseline/baseline:2', corpus='demo', kind='fix_finalize_stem')
        ps.units.finish('fix:finalize:demo:baseline/baseline:2', status='completed', outcome='ok')
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 3

    stems = ['sub/a.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)

    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': st.STATE_TODO})

    monkeypatch.setattr(edd_acts, '_next_unfinalized_fix_round', lambda *a, **k: 2)

    sweep_calls = {'n': 0}

    def _on_build(_build_dir: Path, _state: dict[str, Any]):
        sweep_calls['n'] += 1
        if sweep_calls['n'] == 1:
            return False, 'sub/a.cpp:1:1: error: synthetic\n'
        return True, ''

    builder = _FakeBuilder(on_build_mixed=_on_build)
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(
        bench,
        'run_benchmark_suite',
        lambda *a, **k: ('PASS: 1, FAIL: 0, TOTAL: 1\n', True),
    )
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda *a, **k: False)

    seen_fix_inputs: list[FixWorkflowInput] = []

    def _on_fix(inp: FixWorkflowInput) -> FixWorkflowResult:
        seen_fix_inputs.append(inp)
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='done',
            reconverted=True,
        )

    monkeypatch.setattr(sys.modules[__name__], '_FIX_HOOK_HANDLER', _on_fix)

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='resume',
        runtime_mode='stem',
        fix=True,
        sweep_benchmark=False,
        max_fix_attempts=2,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-sweep-round-{os.getpid()}',
            task_queue=f'tq-edd-sweep-round-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow],
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert len(seen_fix_inputs) == 1
    assert seen_fix_inputs[0].fix_round == 2
    assert seen_fix_inputs[0].max_fix_attempts >= 3


def test_next_unfinalized_fix_round_advances_when_et_entries_settled(tmp_path: Path):
    import orch.edd_activities as edd_acts
    from edd import todo_v2

    probe_db = tmp_path / 'settled.db'
    with Store(probe_db) as ps:
        ps.units.start('fix:finalize:demo:baseline/baseline:1', corpus='demo', kind='fix_finalize_stem')
        ps.units.finish('fix:finalize:demo:baseline/baseline:1', status='completed', outcome='ok')

        # Round 2 has fix:et_commit completed with two entries, one still open -> not settled.
        ps.todo.upsert(todo_v2.Entry(id='g1', status='done', kind='unit', corpus='demo'))
        ps.todo.upsert(todo_v2.Entry(id='g2', status='open', kind='unit', corpus='demo'))
        ps.units.start('fix:et_commit:demo:baseline/baseline:2', corpus='demo', kind='et_commit_gap')
        ps.units.finish(
            'fix:et_commit:demo:baseline/baseline:2',
            status='completed',
            outcome='ok',
            result={'et_entry_id': 'g1', 'et_entry_ids': ['g1', 'g2']},
        )
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 2

    with Store(probe_db) as ps:
        ps.todo.mark_done('g2')
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 3


def test_next_unfinalized_fix_round_advances_when_et_exhausted(tmp_path: Path):
    import orch.edd_activities as edd_acts

    probe_db = tmp_path / 'exhausted.db'
    with Store(probe_db) as ps:
        ps.units.start('fix:et_exhausted:demo:baseline/baseline:1', corpus='demo', kind='et_check_extracted')
        ps.units.finish('fix:et_exhausted:demo:baseline/baseline:1', status='completed', outcome='ok')
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 2


def test_next_unfinalized_fix_round_monotonic_past_orphan_hole_and_missing_todo(tmp_path: Path):
    import orch.edd_activities as edd_acts
    from edd import todo_v2

    probe_db = tmp_path / 'monotonic.db'
    with Store(probe_db) as ps:
        # Round 1: orphaned fix:et_commit (todo missing, no fix:finalize).
        ps.units.start('fix:et_commit:demo:baseline/baseline:1', corpus='demo', kind='et_commit_gap')
        ps.units.finish(
            'fix:et_commit:demo:baseline/baseline:1',
            status='completed',
            outcome='ok',
            result={'et_entry_id': 'orphan_gap', 'et_entry_ids': ['orphan_gap']},
        )
        # Round 2: finalized.
        ps.units.start('fix:finalize:demo:baseline/baseline:2', corpus='demo', kind='fix_finalize_stem')
        ps.units.finish('fix:finalize:demo:baseline/baseline:2', status='completed', outcome='ok')
        # Round 3: done_gap missing from todo, but settled via completed tdd:commit.
        ps.units.start('fix:et_commit:demo:baseline/baseline:3', corpus='demo', kind='et_commit_gap')
        ps.units.finish(
            'fix:et_commit:demo:baseline/baseline:3',
            status='completed',
            outcome='ok',
            result={'et_entry_id': 'done_gap', 'et_entry_ids': ['done_gap']},
        )
        ps.units.start('tdd:commit:done_gap:1', corpus='demo', kind='tdd_commit')
        ps.units.finish(
            'tdd:commit:done_gap:1',
            status='completed',
            outcome='ok',
            result={'committed': True, 'marked_done': True},
        )
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 4

    # Round 4: live_gap present and open -> resumable at round 4.
    with Store(probe_db) as ps:
        ps.todo.upsert(todo_v2.Entry(id='live_gap', status='open', kind='unit', corpus='demo'))
        ps.units.start('fix:et_commit:demo:baseline/baseline:4', corpus='demo', kind='et_commit_gap')
        ps.units.finish(
            'fix:et_commit:demo:baseline/baseline:4',
            status='completed',
            outcome='ok',
            result={'et_entry_id': 'live_gap', 'et_entry_ids': ['live_gap']},
        )
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 4

    # Round 5: crash-backfill fix:et_commit with empty et_entry_ids -> resumable at round 5.
    with Store(probe_db) as ps:
        ps.units.start('fix:et_commit:demo:baseline/baseline:5', corpus='demo', kind='et_commit_gap')
        ps.units.finish(
            'fix:et_commit:demo:baseline/baseline:5',
            status='completed',
            outcome='ok',
            result={'et_entry_id': '', 'et_entry_ids': []},
        )
    assert edd_acts._next_unfinalized_fix_round(probe_db, 'demo', 'baseline/baseline') == 5


def test_edd_sweep_build_failure_blocks_runtime_stage(
    temporal_server,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    from orch.bisect_activities import BISECT_ACTIVITIES
    from orch.bisect_workflow import BisectWorkflow

    stems = ['sub/a.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)

    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': st.STATE_TODO})

    builder = _FakeBuilder(
        on_build_mixed=lambda _bd, _st: (False, 'sub/a.cpp:1:1: error: build fail\n')
    )
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(
        bench,
        'ensure_origin',
        lambda ctx, **k: (ctx.origin_dir.mkdir(parents=True, exist_ok=True) or True),
    )
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda *a, **k: False)
    monkeypatch.setattr(
        sys.modules[__name__],
        '_FIX_HOOK_HANDLER',
        lambda _inp: FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='giveup',
            reason='extraction exhausted all verify retries',
        ),
    )

    wf_input = EddWorkflowInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='resume',
        runtime_mode='bisect',
        fix=True,
        sweep_benchmark=False,
        max_fix_attempts=2,
    )
    res = asyncio.run(
        _run_edd_wf(
            temporal_server,
            wf_input,
            wf_id=f'edd-sweep-gate-{os.getpid()}',
            task_queue=f'tq-edd-sweep-gate-{os.getpid()}',
            workflows=[EddWorkflow, _StubFixWorkflow, BisectWorkflow],
            activities=[
                u_reconcile_crash,
                u_wf_lifecycle,
                *EDD_ACTIVITIES,
                *BISECT_ACTIVITIES,
                _u_test_fix_hook,
            ],
        )
    )

    assert res.status == WorkflowStatus.FAILED.value
    assert res.exit_code == 1
    assert 'build failed' in res.reason
    with Store(db_path) as s:
        bisect_cnt = s.conn.execute(
            "SELECT count(*) FROM units WHERE corpus='demo' AND kind LIKE 'u_bisect_%'"
        ).fetchone()[0]
        assert bisect_cnt == 0


def test_sweep_build_does_not_replay_cached_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    stems = ['sub/a.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)

    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': st.STATE_TODO})

    calls = {'n': 0}

    def _on_build(_bd: Path, _state: dict[str, Any]):
        calls['n'] += 1
        if calls['n'] == 1:
            return False, 'sub/a.cpp:1:1: error: first fail\n'
        return True, ''

    builder = _FakeBuilder(on_build_mixed=_on_build)
    monkeypatch.setattr(builder_seam, 'builder_for', lambda *a, **k: builder)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda *a, **k: False)

    sb_inp = SweepBuildInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        round_no=1,
    )
    res1 = u_sweep_build_all_cpp(sb_inp)
    assert res1.build_ok is False
    assert res1.skipped is False

    res2 = u_sweep_build_all_cpp(sb_inp)
    assert res2.build_ok is True
    assert res2.skipped is False
    assert len(builder.mixed_calls) == 2


def test_u_edd_load_state_allcpp_and_dry_run_do_not_mutate_store(tmp_path: Path) -> None:
    from orch.edd_activities import u_edd_load_state
    from orch.edd_types import EddLoadStateInput

    stems = ['sub/a.f']
    repo, cfg_path, db_path = _init_edd_repo(tmp_path / 'repo', stems=stems)
    target_dir = repo / 'build_demo'
    _materialize_cpp_candidates(target_dir, stems)

    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(target_dir))
        s.stems.replace_all('demo', {'sub/a.f': st.STATE_DIFF})

    res_allcpp = u_edd_load_state(EddLoadStateInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='allcpp',
    ))
    assert res_allcpp.ok is True
    assert res_allcpp.is_baseline is True
    assert res_allcpp.done_stems == 0
    with Store(db_path) as s:
        assert s.stems.get_all('demo')['sub/a.f'] == st.STATE_DIFF

    res_dry = u_edd_load_state(EddLoadStateInput(
        config_path=str(cfg_path),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        action='reset',
        dry_run=True,
    ))
    assert res_dry.ok is True
    with Store(db_path) as s:
        assert s.stems.get_all('demo')['sub/a.f'] == st.STATE_DIFF


def test_generic_builder_align_policy_applies_to_fortran_only_not_cxx_defines(
    tmp_path: Path,
) -> None:
    from alcorpora.private_protocol import CompileEntry, Protocol
    from edd.generic_builder import CorpusLayout, GenericBuilder

    layout = CorpusLayout(
        target_dir=tmp_path,
        protocol_fortran='protocol.json',
        runtime_include='src/alforce',
        policy_flags=('-falign-functions=64', '-DF2C_NO_BLAS'),
    )
    builder = GenericBuilder(layout)
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/a.f90',
                command='gfortran -O2 -c a.f90 -o a.f90.o',
                output='a.f90.o',
                stem='a',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/b.c',
                command='ar qc lib.a b.o',
                output='lib.a',
                stem='b',
                language='cpp',
            ),
        ]
    )
    out = builder._with_align_policy(proto)
    assert '-falign-functions=64' in out.compilation[0].command
    assert '-DF2C_NO_BLAS' not in out.compilation[0].command
    assert '-falign-functions=64' not in out.compilation[1].command


def test_generic_builder_align_policy_keeps_native_c_merge_clean(
    tmp_path: Path,
) -> None:
    """Native .c units carried through both protocols must stay identical so
    merge_variants deduplicates them instead of raising ProtocolError."""
    from alcorpora.private_protocol import CompileEntry, Protocol
    from edd.generic_builder import CorpusLayout, GenericBuilder
    from protocol_variant import merge_variants

    layout = CorpusLayout(
        target_dir=tmp_path,
        protocol_fortran='protocol.json',
        runtime_include='src/alforce',
        policy_flags=('-falign-functions=64', '-DF2C_NO_BLAS'),
    )
    builder = GenericBuilder(layout)
    native_c = CompileEntry(
        directory='${TREE}/build',
        file='${CORPUS}/src/summary.c',
        command='/usr/bin/x86_64-linux-gnu-gcc-15 -O3 -c summary.c -o summary.c.o',
        output='src/summary.c.o',
        stem='src/summary',
        language='cpp',
    )
    fortran = Protocol(compilation=[native_c])
    cpp = Protocol(compilation=[native_c])
    merged = merge_variants(
        builder._with_align_policy(fortran),
        builder._with_align_policy(cpp),
    )
    assert merged.problems() == []
    assert len(merged.compilation) == 1
    assert '-falign-functions=64' in merged.compilation[0].command


def test_generic_builder_default_opt_policy_injects_only_when_missing(
    tmp_path: Path,
) -> None:
    """Default release -O2 is injected only on compile commands without -O*."""
    from alcorpora.private_protocol import CompileEntry, Protocol
    from edd.generic_builder import CorpusLayout, GenericBuilder

    layout = CorpusLayout(
        target_dir=tmp_path,
        protocol_fortran='protocol.json',
        runtime_include='src/alforce',
    )
    builder = GenericBuilder(layout)
    proto = Protocol(
        compilation=[
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/no_opt.f',
                command='gfortran -g -w -c no_opt.f -o no_opt.o',
                output='no_opt.o',
                stem='no_opt',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/has_o3.f90',
                command='gfortran -O3 -g -c has_o3.f90 -o has_o3.o',
                output='has_o3.o',
                stem='has_o3',
                language='fortran',
            ),
            CompileEntry(
                directory='${TREE}/build',
                file='${CORPUS}/explicit_o0.f90',
                command='gfortran -O0 -g -c explicit_o0.f90 -o explicit_o0.o',
                output='explicit_o0.o',
                stem='explicit_o0',
                language='fortran',
            ),
        ]
    )
    out = builder._with_default_opt_policy(proto, '-O2')
    assert '-O2' in out.compilation[0].command
    assert '-O3' in out.compilation[1].command and '-O2' not in out.compilation[1].command
    assert '-O0' in out.compilation[2].command and '-O2' not in out.compilation[2].command


