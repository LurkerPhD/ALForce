"""Comprehensive tests for P7 fine-grained ``BisectWorkflow`` + ``Store.bisect``.

Covers:
1. ``Store.bisect`` persistence round-trip (``set[str]``, ``batch_queue``,
   ``layer_queue``, ``timeout_retried`` nested tuples, ``cur_converted``
   ``None`` vs ``set``, ``bisect_ckpt.json`` atomic export, ``delete``, and
   seamless upgrade of pre-P7 SQLite DBs lacking ``bisect_state``).
2. Happy-path bisect isolating a bad stem (build/bench split) ->
   ``u_bisect_report`` -> ``u_bisect_final_probe`` (``COMPLETED``).
3. Isolated bad stem with ``fix=True`` -> ``u_bisect_batch_bench_classify``
   hands off to ``FixWorkflow`` child (C6) -> ``u_bisect_after_fix`` ->
   immediate re-verification -> ``COMPLETED`` with 0 bad stems.
4. Graceful ``request_stop`` mid-bisect after batch 1 -> exits ``PAUSED``
   (``exit_code=76``); resume picks up from ``Store.bisect`` at batch 2
   without re-running batch 1 or setup (``u_bisect_ensure_origin`` skipped!).
5. ``GLOBAL_FAIL`` aborts bisect cleanly (``FAILED``, ``exit_code=1``) and
   ``agent_failed`` from ``FixWorkflow`` child exits ``75``.
6. ``continue_as_new`` across batches preserves ``batches_processed`` and
   never re-runs setup.
7. ``find_bad_apples.py --temporal`` exit-code mapping + CLI/worker exports.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from temporalio import activity as act_mod
from temporalio import workflow as wf_mod
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import find_bad_apples  # noqa: E402
from alcorpora.verify import reference as bench_mod  # noqa: E402
from edd import builder_seam, config as edd_config, lock as lock_mod  # noqa: E402
from edd import reconcile as reconcile_mod  # noqa: E402
from edd.modules import bisect_mods, edd_mods  # noqa: E402
from edd.store import Store  # noqa: E402
from orch.bisect_activities import BISECT_ACTIVITIES  # noqa: E402
from orch.bisect_types import (  # noqa: E402
    BisectWorkflowInput,
    BisectWorkflowResult,
)
from orch.bisect_workflow import (  # noqa: E402
    AGENT_EXIT_CODE,
    BISECT_WORKFLOW,
    PAUSE_EXIT_CODE,
    BisectWorkflow,
    build_bisect_input,
    register_bisect_cli,
)
from orch.client import (  # noqa: E402
    connect_client,
    server_down,
    server_up,
    signal_stop,
    start_workflow,
)
from orch.fix_types import FixWorkflowInput, FixWorkflowResult  # noqa: E402
from orch.signals import WorkflowStatus  # noqa: E402
from orch.unit import u_reconcile_crash, u_wf_lifecycle  # noqa: E402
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


def _init_bisect_repo(
    repo: Path,
    stems: list[str],
    *,
    initial_state: str = 'PASS',
) -> tuple[Path, Path, Path]:
    """Create a minimal git repo, synthetic corpus config, sources, and DB."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Tester')

    (repo / 'src').mkdir(exist_ok=True)
    (repo / 'src' / 'transpiler.py').write_text('VERSION = 1\n', encoding='utf-8')
    (repo / 'tests').mkdir(exist_ok=True)
    (repo / 'tests' / 'test_dummy.py').write_text(
        'def test_ok():\n    assert True\n', encoding='utf-8'
    )

    src_dir = repo / 'corpus_src' / 'src'
    src_dir.mkdir(parents=True, exist_ok=True)
    source_paths: list[str] = []
    for key in stems:
        fname = key.split('/', 1)[1] if '/' in key else key
        fpath = src_dir / fname
        fpath.write_text(
            f'      subroutine {fpath.stem}()\n      end\n',
            encoding='utf-8',
        )
        source_paths.append(str(fpath))

    target_dir = repo / 'build_demo'
    target_dir.mkdir(parents=True, exist_ok=True)
    cpp_cand = target_dir / 'cpp_candidates'
    cpp_cand.mkdir(parents=True, exist_ok=True)
    for key in stems:
        sub = Path(key).parent
        base = Path(key).stem
        out_dir = cpp_cand / sub
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f'{base}.cpp').write_text(f'// {key}\n', encoding='utf-8')
    (cpp_cand / '_pipeline_done').write_text('done\n', encoding='utf-8')
    (cpp_cand / 'parse.json').write_text(
        json.dumps({'files': {}, 'modules': {}}), encoding='utf-8'
    )

    corpus_cfg = repo / 'demo_corpus.json'
    corpus_cfg.write_text(
        json.dumps({
            'project': 'demo',
            'target_dir': str(target_dir),
            'source_dir': str(repo / 'corpus_src'),
            'sources': source_paths,
            'source_to_dir': {p: 'src' for p in source_paths},
        }),
        encoding='utf-8',
    )

    db_path = repo / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.stems.replace_all(
            'demo',
            {k: initial_state for k in stems},
            target_dir=str(target_dir),
        )

    (repo / '.gitignore').write_text(
        'build_*/\n.alforce/\ncorpus_src/\ndemo_corpus.json\n',
        encoding='utf-8',
    )
    _git(repo, 'add', '.gitignore', 'src/', 'tests/')
    _git(repo, 'commit', '-qm', 'base')
    return repo, corpus_cfg, db_path


class _FakeBuilder:
    """Deterministic fake builder for bisect workflow tests."""

    BINARY_NAME = 'demo_exe'

    def __init__(
        self,
        *,
        fail_build_stems: set[str] | None = None,
        global_build_error: str = '',
        on_build: Any = None,
    ):
        self.fail_build_stems = set(fail_build_stems or ())
        self.global_build_error = global_build_error
        self.on_build = on_build
        self.builds: list[set[str]] = []

    def _get_flags(self, mode: str):
        return (['-O2'], ['-O2'])

    def _stem_compiled_as_cpp(self, build_curr: Path, stem: str, cand: Path) -> bool:
        return True

    def _build_mixed(
        self,
        build_curr: Path,
        state: dict[str, Any],
        jobs: int,
        fflags: Any,
        cxxflags: Any,
        *,
        clean: bool = False,
        incremental: bool = False,
        cpp_candidates_dir: Path | None = None,
        prev_converted: set[str] | None = None,
    ) -> tuple[bool, str]:
        stem_status = state.get('stem_status', {})
        converted = {k for k, v in stem_status.items() if v in ('PASS', 'WIP')}
        self.builds.append(set(converted))
        if self.on_build is not None:
            self.on_build(converted)
        if self.global_build_error:
            return False, self.global_build_error
        bad_hit = converted & self.fail_build_stems
        if bad_hit:
            names = ', '.join(f'{Path(k).stem}.cpp:1:1: error: boom' for k in sorted(bad_hit))
            return False, names
        exe = build_curr / 'bin' / self.BINARY_NAME
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_bytes(b'fake-binary')
        return True, 'build ok'


class _FakeDeps:
    """Minimal dependency graph where every stem is in a single layer."""

    def __init__(self, keys: list[str]):
        self.keys = list(keys)
        self.module_defs: dict[str, set[str]] = {}
        self.module_uses: dict[str, set[str]] = {}
        self.producers: dict[str, set[str]] = {k: set() for k in keys}
        self.consumers: dict[str, set[str]] = {k: set() for k in keys}

    def producer_ready(self, key: str, statuses: dict[str, str]) -> bool:
        return True


def _patch_synthetic_corpus(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stems: list[str],
    builder: _FakeBuilder,
    bad_bench_stems: set[str],
    on_bench: Any = None,
    origin_calls: list[int] | None = None,
    fix_trigger_states: tuple[str, ...] = ('BUILD_FAIL', 'DIFF', 'CRASHED', 'TIMEOUT'),
) -> None:
    """Patch builder, benchmark, reconcile, and dependency index for fast E2E."""
    monkeypatch.setattr(
        builder_seam,
        'builder_for',
        lambda cfg, target_dir=None, args=None: builder,
    )
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda ctx: None)
    monkeypatch.setattr(edd_mods, 'edd_ensure_candidates', lambda ctx: 'next')
    monkeypatch.setattr(edd_mods, 'edd_fix_f2c_failures', lambda ctx: 'next')
    monkeypatch.setattr(edd_mods, 'edd_fix_build_failures', lambda ctx: 'next')

    def _fake_load_config(path: Path, resolve_plan_now: bool = True) -> dict[str, Any]:
        raw = json.loads(Path(path).read_text(encoding='utf-8'))
        srcs = [Path(p) for p in raw.get('sources', [])]
        raw['target_dir'] = Path(raw['target_dir'])
        raw['sources'] = srcs
        raw['source_to_dir'] = {p: 'src' for p in srcs}
        raw['_config_dir'] = Path(path).parent
        return raw

    monkeypatch.setattr(edd_config, 'load_config', _fake_load_config)
    monkeypatch.setattr(
        edd_config.Tuning,
        'load',
        classmethod(
            lambda cls: SimpleNamespace(
                fix_trigger_states=fix_trigger_states,
                max_fix_attempts=3,
                max_verify_retries=3,
            )
        ),
    )

    def _fake_ensure_origin(ctx, mode='release', timeout=1800) -> bool:
        if origin_calls is not None:
            origin_calls.append(1)
        return True

    monkeypatch.setattr(bench_mod, 'ensure_origin', _fake_ensure_origin)

    def _fake_build_dep_index(ctx):
        ctx.deps = _FakeDeps(stems)
        ctx.dep_order = list(stems)
        all_srcs = list(ctx.cfg.get('sources', []))
        s2d = dict(ctx.cfg.get('source_to_dir', {}))
        return all_srcs, s2d

    monkeypatch.setattr(edd_mods, 'build_dependency_index', _fake_build_dep_index)
    monkeypatch.setattr(
        bisect_mods,
        '_build_layer_queue',
        lambda ctx: [(0, [k for k in ctx.suspect if k in ctx.stem_status])]
        if ctx.suspect
        else [],
    )
    monkeypatch.setattr(bisect_mods, '_publish_web', lambda ctx: None)
    monkeypatch.setattr(bisect_mods, '_emit_event', lambda ctx, ev: None)

    def _fake_run_bench(
        exe, *, cfg=None, origin_dir=None, keep_going=False, build_dir=None
    ) -> tuple[str, bool]:
        last_built = builder.builds[-1] if builder.builds else set()
        if on_bench is not None:
            on_bench(last_built)
        hit = last_built & bad_bench_stems
        if hit:
            return 'SUMMARY: 0 pass, 1 diff, 0 crash, 0 timeout\nDIFF: case_1', False
        return 'SUMMARY: 1 pass, 0 diff, 0 crash, 0 timeout\n', True

    monkeypatch.setattr(bench_mod, 'run_benchmark_suite', _fake_run_bench)
    monkeypatch.setattr(
        bench_mod,
        'extract_fail_details',
        lambda out, ok: '' if ok else 'DIFF: case_1',
    )
    monkeypatch.setattr(bench_mod, 'parse_total_cpu', lambda out, cfg: 0.1)


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


@pytest.fixture(scope='module')
def temporal_server():
    """Start one SQLite-backed Temporal dev server under /tmp/lane-j/ for the module."""
    base = Path('/tmp/lane-j') / f'bisect-wf-srv-{os.getpid()}'
    base.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    ui_port = _free_port()
    address = f'127.0.0.1:{port}'
    pid_path = base / 'temporal.pid.json'
    db_path = base / 'temporal.db'
    log_path = base / 'temporal.log'

    server_up(
        repo_root=base,
        db_path=db_path,
        address=address,
        ui_port=ui_port,
        pid_path=pid_path,
        log_path=log_path,
        wait_timeout=25.0,
    )
    try:
        yield address
    finally:
        server_down(repo_root=base, pid_path=pid_path, timeout=10.0)
        shutil.rmtree(base, ignore_errors=True)


# ── Test 1: Store.bisect persistence round-trip & schema upgrade ─────────

def test_store_bisect_roundtrip(tmp_path):
    db_path = tmp_path / 'state.db'

    original = {
        'clean': {'src/a.f90', 'src/b.f90'},
        'suspect': ['src/c.f90', 'src/d.f90'],
        'bad': {'src/e.f90'},
        'pending': ['src/p.f90'],
        'batch_queue': [
            (['src/c.f90'], 2, 1),
            (['src/d.f90'], 2, None),
        ],
        'layer_queue': [
            (0, ['src/c.f90', 'src/d.f90']),
            (1, ['src/m.f90']),
        ],
        'timeout_retried': {
            (('src/c.f90', 'src/d.f90'), 1),
            (('src/c.f90',), 2),
        },
        'cur_converted': {'src/a.f90', 'src/c.f90'},
        'bisect_log_seq': 7,
        'all_cpp_probe_passed': True,
    }

    with Store(db_path) as s:
        assert s.bisect.load('demo') is None
        s.bisect.save('demo', original, updated='2026-12-12 12:00:00')

        loaded = s.bisect.load('demo')
        assert loaded is not None
        assert loaded['clean'] == original['clean']
        assert isinstance(loaded['clean'], set)
        assert loaded['suspect'] == original['suspect']
        assert loaded['bad'] == original['bad']
        assert isinstance(loaded['bad'], set)
        assert loaded['pending'] == original['pending']
        assert loaded['batch_queue'] == original['batch_queue']
        assert loaded['layer_queue'] == original['layer_queue']
        assert loaded['timeout_retried'] == original['timeout_retried']
        assert isinstance(loaded['timeout_retried'], set)
        assert loaded['cur_converted'] == original['cur_converted']
        assert isinstance(loaded['cur_converted'], set)
        assert loaded['bisect_log_seq'] == 7
        assert loaded['all_cpp_probe_passed'] is True
        assert loaded['updated'] == '2026-12-12 12:00:00'

        # Verify cur_converted=None round-trips as None (not empty set)
        s.bisect.save('demo', {**original, 'cur_converted': None})
        loaded_none = s.bisect.load('demo')
        assert loaded_none is not None
        assert loaded_none['cur_converted'] is None

        # Verify delete
        assert s.bisect.delete('demo') is True
        assert s.bisect.load('demo') is None
        assert s.bisect.delete('demo') is False


def test_store_seamless_upgrade_adds_bisect_state_table(tmp_path):
    """Existing pre-P7 DBs (which already have ``meta``) upgrade seamlessly."""
    db_path = tmp_path / 'legacy.db'
    conn = sqlite3.connect(str(db_path))
    conn.execute('CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    conn.execute('INSERT INTO meta(key, value) VALUES ("schema_version", "1")')
    conn.commit()
    conn.close()

    with Store(db_path) as s:
        s.bisect.save('legacy', {'clean': {'src/a.f90'}, 'suspect': [], 'bad': set()})
        loaded = s.bisect.load('legacy')
        assert loaded is not None
        assert loaded['clean'] == {'src/a.f90'}
        assert s.check() == []


# ── Test 2: Happy-path bisect isolating a bad stem ───────────────────────

def test_bisect_workflow_happy_path_isolates_bad_stem(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/a.f90', 'src/b.f90', 'src/c.f90', 'src/d.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    builder = _FakeBuilder()
    bad_set = {'src/c.f90'}
    bench_calls: list[set[str]] = []
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems=bad_set,
        on_bench=lambda s: bench_calls.append(set(s)),
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-happy-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        fix=False,
                        resume=False,
                        batch_size=2,
                    ),
                    workflow_id=f'wf-bisect-happy-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.bad_stems == ['src/c.f90']
    assert res.clean_count == 3
    assert res.batches_processed >= 3
    assert len(builder.builds) == res.batches_processed
    assert len(bench_calls) == res.batches_processed

    with Store(db_path) as s:
        bstate = s.bisect.load('demo')
        assert bstate is not None
        assert bstate['bad'] == {'src/c.f90'}
        assert bstate['clean'] == {'src/a.f90', 'src/b.f90', 'src/d.f90'}
        assert bstate['suspect'] == []


# ── Stub child workflows for FixWorkflow boundary tests (C6) ─────────────

_STUB_FIX_STATE: dict[str, Any] = {'fixed_keys': [], 'bad_set': set()}


@act_mod.defn(name='u_stub_apply_fix')
def _u_stub_apply_fix(key: str) -> str:
    _STUB_FIX_STATE['fixed_keys'].append(key)
    _STUB_FIX_STATE['bad_set'].discard(key)
    return 'done'


@wf_mod.defn(name='FixWorkflow', sandboxed=False)
class _StubFixWorkflow:
    @wf_mod.run
    async def run(self, inp: FixWorkflowInput) -> FixWorkflowResult:
        from datetime import timedelta

        await wf_mod.execute_activity(
            'u_stub_apply_fix',
            inp.key,
            result_type=str,
            start_to_close_timeout=timedelta(seconds=30),
        )
        return FixWorkflowResult(
            status=WorkflowStatus.COMPLETED.value,
            fix_outcome='done',
            et_entry_id='gap_b',
            reconverted=True,
            exit_code=0,
        )


@wf_mod.defn(name='FixWorkflow', sandboxed=False)
class _FailingAgentFixWorkflow:
    @wf_mod.run
    async def run(self, inp: FixWorkflowInput) -> FixWorkflowResult:
        return FixWorkflowResult(
            status=WorkflowStatus.FAILED.value,
            fix_outcome='agent_failed',
            exit_code=AGENT_EXIT_CODE,
            reason='synthetic agent crash',
        )


# ── Test 3: Isolated bad stem with fix=True invokes FixWorkflow child ────

def test_bisect_workflow_fix_child_workflow_repairs_bad_stem(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/a.f90', 'src/b.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    bad_set = {'src/b.f90'}
    _STUB_FIX_STATE['fixed_keys'] = []
    _STUB_FIX_STATE['bad_set'] = bad_set
    builder = _FakeBuilder()
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems=bad_set,
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-fix-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW, _StubFixWorkflow],
                activities=[u_reconcile_crash, u_wf_lifecycle, _u_stub_apply_fix, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        fix=True,
                        batch_size=2,
                    ),
                    workflow_id=f'wf-bisect-fix-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert _STUB_FIX_STATE['fixed_keys'] == ['src/b.f90']
    assert res.bad_stems == []
    assert res.clean_count == 2


# ── Test 4: Graceful request_stop mid-bisect & lossless resume ───────────

def test_bisect_workflow_graceful_stop_and_resume(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/a.f90', 'src/b.f90', 'src/c.f90', 'src/d.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    bad_set = {'src/d.f90'}
    origin_calls: list[int] = []
    batch1_started = threading.Event()
    allow_batch1_finish = threading.Event()
    bench_batches: list[set[str]] = []

    def _on_bench(converted: set[str]) -> None:
        bench_batches.append(set(converted))
        if len(bench_batches) == 1:
            batch1_started.set()
            allow_batch1_finish.wait(timeout=10.0)

    builder = _FakeBuilder()
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems=bad_set,
        on_bench=_on_bench,
        origin_calls=origin_calls,
    )

    async def _run() -> tuple[BisectWorkflowResult, BisectWorkflowResult]:
        client = await connect_client(temporal_server)
        tq = f'bisect-stop-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                # Run 1: stop mid-batch-1 -> finishes batch 1 and pauses cleanly
                wf1_id = f'wf-bisect-stop1-{_free_port()}'
                h1 = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        fix=False,
                        resume=False,
                        batch_size=2,
                    ),
                    workflow_id=wf1_id,
                    task_queue=tq,
                )
                assert await asyncio.to_thread(batch1_started.wait, 15.0)
                await signal_stop(client, wf1_id, reason='operator pause')
                allow_batch1_finish.set()
                res1 = await h1.result()

                # Run 2: resume from Store.bisect without re-running batch 1 or origin
                wf2_id = f'wf-bisect-resume2-{_free_port()}'
                h2 = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        fix=False,
                        resume=True,
                        batch_size=2,
                    ),
                    workflow_id=wf2_id,
                    task_queue=tq,
                )
                res2 = await h2.result()
                return res1, res2

    res1, res2 = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res1.status == WorkflowStatus.PAUSED.value
    assert res1.exit_code == PAUSE_EXIT_CODE
    assert res1.batches_processed == 1
    assert res1.clean_count == 2  # batch 1 = {a, b} passed before pause

    assert res2.status == WorkflowStatus.COMPLETED.value
    assert res2.exit_code == 0
    assert res2.bad_stems == ['src/d.f90']
    assert res2.clean_count == 3
    # u_bisect_ensure_origin ran ONLY ONCE across pause + resume (idempotent via units table)
    assert len(origin_calls) == 1


# ── Test 5: GLOBAL_FAIL (exit 1) and agent_failed (exit 75) ──────────────

def test_bisect_workflow_global_fail_aborts_cleanly(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/a.f90', 'src/b.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    # Build error names an unrelated file -> _global_build_failure triggers GLOBAL_FAIL
    builder = _FakeBuilder(
        global_build_error='CMake Error: Cannot find source file: unrelated_xyz.f'
    )
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems=set(),
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-gfail-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        batch_size=2,
                    ),
                    workflow_id=f'wf-bisect-gfail-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res.status == WorkflowStatus.FAILED.value
    assert res.exit_code == 1
    assert 'unrelated_xyz.f' in res.reason


def test_bisect_workflow_agent_failed_exits_75(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/bad.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    builder = _FakeBuilder()
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems={'src/bad.f90'},
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-afail-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW, _FailingAgentFixWorkflow],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        fix=True,
                        batch_size=2,
                    ),
                    workflow_id=f'wf-bisect-afail-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res.status == WorkflowStatus.FAILED.value
    assert res.exit_code == AGENT_EXIT_CODE


# ── Test 6: continue_as_new across batches ───────────────────────────────

def test_bisect_workflow_continue_as_new_preserves_progress(
    tmp_path, monkeypatch, temporal_server
):
    stems = ['src/a.f90', 'src/b.f90', 'src/c.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    origin_calls: list[int] = []
    builder = _FakeBuilder()
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems={'src/c.f90'},
        origin_calls=origin_calls,
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-can-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        batch_size=3,
                        continue_as_new_every=1,
                    ),
                    workflow_id=f'wf-bisect-can-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert check_tree_monotonic.check_db(db_path) == []
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.bad_stems == ['src/c.f90']
    assert res.clean_count == 2
    assert res.batches_processed == 3
    assert len(origin_calls) == 1


# ── Test 7: find_bad_apples.py --temporal exit-code mapping & CLI helpers ─

@pytest.mark.parametrize(
    'wf_res, expected_rc',
    [
        (BisectWorkflowResult(status=WorkflowStatus.COMPLETED.value, exit_code=0), 0),
        (BisectWorkflowResult(status=WorkflowStatus.PAUSED.value, exit_code=76), 76),
        (BisectWorkflowResult(status=WorkflowStatus.FAILED.value, exit_code=75), 75),
        (BisectWorkflowResult(status=WorkflowStatus.FAILED.value, exit_code=1), 1),
        ({'status': WorkflowStatus.PAUSED.value}, 76),
        ({'status': WorkflowStatus.COMPLETED.value}, 0),
    ],
)
def test_find_bad_apples_temporal_exit_code_mapping(
    tmp_path, monkeypatch, wf_res, expected_rc
):
    import orch.client as client_mod

    class _FakeHandle:
        async def result(self):
            return wf_res

    async def _fake_connect(address, namespace='default'):
        return object()

    async def _fake_start(client, wf_run, wf_input, *, workflow_id, task_queue):
        assert isinstance(wf_input, BisectWorkflowInput)
        return _FakeHandle()

    monkeypatch.setattr(client_mod, 'connect_client', _fake_connect)
    monkeypatch.setattr(client_mod, 'start_workflow', _fake_start)

    cfg = tmp_path / 'demo.json'
    cfg.write_text('{}', encoding='utf-8')
    ns = argparse.Namespace(
        config=str(cfg),
        batches=4,
        target=['PASS'],
        all_cpp=False,
        resume=False,
        fix=False,
        agent='claude',
        mode='release',
        max_batches=0,
        address='127.0.0.1:7233',
        namespace='default',
        task_queue='alforce',
        workflow_id='wf-test',
        db=str(tmp_path / 'state.db'),
        dry_run=False,
        jobs=4,
    )
    assert find_bad_apples.run_bisect_workflow(ns) == expected_rc


def test_register_bisect_cli_and_build_bisect_input(tmp_path):
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None)
    ap.add_argument('--repo-root', default=None)
    ap.add_argument('--db', default=None)
    ap.add_argument('--mode', default='release')
    ap.add_argument('--fix', action='store_true')
    ap.add_argument('--resume', action='store_true')
    register_bisect_cli(ap)

    cfg = tmp_path / 'c.json'
    cfg.write_text('{}', encoding='utf-8')
    args = ap.parse_args([
        '--config', str(cfg),
        '--batches', '5',
        '--max-batches', '12',
        '--all-cpp',
        '--bisect-target', 'TODO', 'DIFF',
        '--fix',
    ])
    inp = build_bisect_input(args)
    assert inp.config_path == str(cfg.resolve())
    assert inp.batch_size == 5
    assert inp.max_batches == 12
    assert inp.all_cpp is True
    assert inp.target == ['TODO', 'DIFF']
    assert inp.fix is True
    assert BISECT_WORKFLOW is BisectWorkflow
    assert len(BISECT_ACTIVITIES) == 10


@pytest.mark.parametrize('rc', [0, 1, 75, 76])
def test_find_bad_apples_main_defaults_to_temporal(tmp_path, monkeypatch, rc):
    cfg = tmp_path / 'demo.json'
    cfg.write_text('{}', encoding='utf-8')
    seen = []

    def _fake_run(args):
        seen.append(args.config)
        return rc

    monkeypatch.setattr(find_bad_apples, 'run_bisect_workflow', _fake_run)
    monkeypatch.setattr(sys, 'argv', ['find_bad_apples.py', '-c', str(cfg)])
    with pytest.raises(SystemExit) as exc:
        find_bad_apples.main()
    assert exc.value.code == rc
    assert seen == [str(cfg)]


def test_bisect_false_clean_preserves_batch_and_resume_heals_orphaned_suspect(
    tmp_path, monkeypatch, temporal_server
):
    """FALSE_CLEAN keeps the failed batch queued, and resume heals any orphaned suspects."""
    stems = ['src/a.f90', 'src/b.f90', 'src/c.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    builder = _FakeBuilder()
    monkeypatch.setattr(builder, '_stem_compiled_as_cpp', lambda *_a, **_kw: False)
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems={'src/a.f90'},
    )

    async def _run() -> BisectWorkflowResult:
        client = await connect_client(temporal_server)
        tq = f'bisect-fc-{os.getpid()}-{_free_port()}'
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                client,
                task_queue=tq,
                workflows=[BISECT_WORKFLOW],
                activities=[u_reconcile_crash, u_wf_lifecycle, *BISECT_ACTIVITIES],
                activity_executor=executor,
            ):
                handle = await start_workflow(
                    client,
                    BisectWorkflow.run,
                    BisectWorkflowInput(
                        config_path=str(cfg_path),
                        repo_root=str(repo),
                        db_path=str(db_path),
                        corpus='demo',
                        mode='release',
                        batch_size=3,
                    ),
                    workflow_id=f'wf-bisect-fc-{_free_port()}',
                    task_queue=tq,
                )
                return await handle.result()

    res = asyncio.run(_run())
    assert res.status == WorkflowStatus.FAILED.value

    with Store(db_path) as s:
        bstate = s.bisect.load('demo')
        assert bstate is not None
        queued_after_fc = {k for b, _, _ in bstate['batch_queue'] for k in b}
        assert 'src/b.f90' in queued_after_fc, 'aborted batch must stay on batch_queue'

        # Also simulate an orphaned suspect (like pre-fix FALSE_CLEAN DB state)
        # where batch_queue has another batch while 'src/b.f90' is missing from both queues.
        s.bisect.save(
            'demo',
            {
                'suspect': ['src/a.f90', 'src/b.f90'],
                'clean': {'src/c.f90'},
                'bad': set(),
                'batch_queue': [(['src/a.f90'], 1, None)],
                'layer_queue': [],
                'cur_converted': None,
                'bisect_log_seq': 2,
                'timeout_retried': set(),
            },
        )

    from orch.bisect_activities import u_bisect_prepare
    from orch.bisect_types import BisectPrepareInput

    prep = u_bisect_prepare(
        BisectPrepareInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            resume=True,
            batch_size=3,
        )
    )
    assert prep.ok is True and prep.has_work is True
    with Store(db_path) as s:
        healed = s.bisect.load('demo')
        assert healed is not None
        assert healed['clean'] == {'src/c.f90'}
        queued = {k for b, _, _ in healed['batch_queue'] for k in b} | {
            k for _, ks in healed['layer_queue'] for k in ks
        }
        assert queued == {'src/a.f90', 'src/b.f90'}


def test_bisect_prepare_initial_fix_round_avoids_crashed_round_collision(
    tmp_path, monkeypatch
):
    """Resuming bisect after a crashed FixWorkflow reports prior max fix_round."""
    stems = ['src/a.f90', 'src/b.f90']
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    _patch_synthetic_corpus(
        monkeypatch, stems=stems, builder=_FakeBuilder(), bad_bench_stems=set(),
    )
    with Store(db_path) as s:
        s.units.start(
            'fix:begin:demo:src/a.f90:2',
            workflow_id='EDD↳提取-demo-二分定位-a-第2轮-120000',
            corpus='demo',
            stage='runtime',
            kind='fix_begin',
        )
        s.units.finish('fix:begin:demo:src/a.f90:2', status='completed')

    from orch.bisect_activities import u_bisect_prepare
    from orch.bisect_types import BisectPrepareInput

    prep = u_bisect_prepare(
        BisectPrepareInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            resume=False,
            batch_size=3,
        )
    )
    assert prep.ok is True
    assert prep.initial_fix_round == 2


def test_store_bisect_batch_meta_roundtrip_and_legacy_decode(tmp_path):
    """Store.bisect round-trips 4-element batch_meta and loads legacy 3-element rows."""
    import json

    db_path = tmp_path / 'state.db'
    meta_0 = {
        'parent_unit_key': 'bisect:batch_build:demo:1:h1',
        'retest_anchor_uk': '',
        'layer': 2,
        'layer_total': 10,
        'slice_start': 1,
        'slice_end': 5,
        'split_depth': 1,
        'is_retest': False,
    }
    state = {
        'clean': set(),
        'suspect': ['src/a.f90', 'src/b.f90'],
        'bad': set(),
        'pending': [],
        'batch_queue': [(['src/a.f90'], 3, 1), (['src/b.f90'], 3, None)],
        'batch_meta': [meta_0, {}],
        'layer_queue': [],
        'timeout_retried': set(),
        'cur_converted': None,
        'bisect_log_seq': 1,
        'all_cpp_probe_passed': False,
    }
    with Store(db_path) as s:
        s.bisect.save('demo', state)
        raw = json.loads(
            s.conn.execute(
                'SELECT batch_queue_json FROM bisect_state WHERE corpus = ?',
                ('demo',),
            ).fetchone()[0]
        )
        assert len(raw[0]) == 4 and raw[0][3] == meta_0
        assert len(raw[1]) == 3  # empty meta stays compact 3-element tuple

        loaded = s.bisect.load('demo')
        assert loaded is not None
        assert loaded['batch_queue'] == state['batch_queue']
        assert loaded['batch_meta'] == [meta_0, {}]

        # Simulate legacy 3-element row written before Option A.
        s.conn.execute(
            'UPDATE bisect_state SET batch_queue_json = ? WHERE corpus = ?',
            (json.dumps([[['src/a.f90'], 1, None]]), 'demo'),
        )
        s.conn.commit()
        legacy = s.bisect.load('demo')
        assert legacy is not None
        assert legacy['batch_queue'] == [(['src/a.f90'], 1, None)]
        assert legacy['batch_meta'] == [{}]


def test_bisect_10_files_native_parent_unit_key_and_slices(tmp_path, monkeypatch):
    """10-file bisect with batch_size=2 persists native parent_unit_key and slice meta."""
    from orch import bisect_activities
    from orch.bisect_types import (
        BisectAfterFixInput,
        BisectBatchBenchClassifyInput,
        BisectBatchBuildInput,
        BisectPrepareInput,
    )

    stems = [f'src/f{i:02d}.f90' for i in range(1, 11)]
    repo, cfg_path, db_path = _init_bisect_repo(tmp_path / 'repo', stems)
    # f04 fails twice (testing multi-round retest siblings under original NEEDS_FIX);
    # f09 fails once (testing second root slice [6-10/10] split).
    remaining_fails = {'src/f04.f90': 2, 'src/f09.f90': 1}
    builder = _FakeBuilder()
    _patch_synthetic_corpus(
        monkeypatch,
        stems=stems,
        builder=builder,
        bad_bench_stems=set(),
    )

    def _fake_bench(ctx, keep_going=False):
        hit = sorted(
            k for k in ctx.batch
            if remaining_fails.get(k, 0) > 0
        )
        if hit:
            return f'DIFF {hit[0]}', f'DIFF {hit[0]}', 0.1
        return 'PASS 10/10', '', 0.1

    from orch import unit as orch_unit
    monkeypatch.setattr(bisect_activities, '_run_bench_only', _fake_bench)
    monkeypatch.setattr(
        bisect_activities,
        '_activity_meta',
        lambda: ('wf-bisect-10', 'run-1', 1),
    )
    monkeypatch.setattr(
        orch_unit,
        '_activity_meta',
        lambda: ('wf-bisect-10', 'run-1', 1),
    )
    monkeypatch.setattr(
        bisect_mods,
        '_batch_stems_verified',
        lambda ctx, batch: True,
    )

    prep = bisect_activities.u_bisect_prepare(
        BisectPrepareInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            fix=True,
            batch_size=2,
        )
    )
    assert prep.ok is True and prep.has_work is True

    # Run full bisect loop via real activities (max 40 iterations guard).
    for _ in range(40):
        bbuild = bisect_activities.u_bisect_batch_build(
            BisectBatchBuildInput(
                config_path=str(cfg_path),
                repo_root=str(repo),
                db_path=str(db_path),
                corpus='demo',
                batch_size=2,
            )
        )
        if not bbuild.has_batch:
            break
        cls_res = bisect_activities.u_bisect_batch_bench_classify(
            BisectBatchBenchClassifyInput(
                config_path=str(cfg_path),
                repo_root=str(repo),
                db_path=str(db_path),
                corpus='demo',
                fix=True,
                batch_size=2,
                batch=list(bbuild.batch),
                batch_level=bbuild.batch_level,
                cur_layer=bbuild.cur_layer,
                cur_seq=bbuild.cur_seq,
                cur_parent=bbuild.cur_parent,
                build_ok=bbuild.build_ok,
                fail_details=bbuild.fail_details,
                log_path=bbuild.log_path,
                build_unit_key=bbuild.unit_key,
                batch_parent_unit_key=bbuild.parent_unit_key,
                retest_anchor_uk=bbuild.retest_anchor_uk,
                layer_total=bbuild.layer_total,
                slice_start=bbuild.slice_start,
                slice_end=bbuild.slice_end,
                split_depth=bbuild.split_depth,
                is_retest=bbuild.is_retest,
            )
        )
        if cls_res.needs_fix:
            remaining_fails[cls_res.key] = max(0, remaining_fails[cls_res.key] - 1)
            bisect_activities.u_bisect_after_fix(
                BisectAfterFixInput(
                    config_path=str(cfg_path),
                    repo_root=str(repo),
                    db_path=str(db_path),
                    corpus='demo',
                    key=cls_res.key,
                    batch_level=bbuild.batch_level,
                    cur_layer=bbuild.cur_layer,
                    cur_seq=bbuild.cur_seq,
                    cur_parent=bbuild.cur_parent,
                    fix_outcome='done',
                    fail_details=cls_res.fail_details,
                    build_unit_key=bbuild.unit_key,
                    retest_anchor_uk=bbuild.retest_anchor_uk,
                    layer_total=bbuild.layer_total,
                    slice_start=bbuild.slice_start,
                    slice_end=bbuild.slice_end,
                    split_depth=bbuild.split_depth,
                )
            )
    else:
        raise AssertionError('bisect loop did not terminate')

    import json
    with Store(db_path) as s:
        rows = [
            dict(r)
            for r in s.conn.execute(
                'SELECT id, unit_key, parent_unit_key, kind, result_json '
                'FROM units WHERE kind IN (?, ?) ORDER BY id',
                ('u_bisect_batch_build', 'u_bisect_batch_bench_classify'),
            ).fetchall()
        ]
    builds = []
    benches_by_seq: dict[int, dict[str, Any]] = {}
    for r in rows:
        rj = json.loads(r['result_json'] or '{}')
        if r['kind'] == 'u_bisect_batch_build':
            builds.append((r, rj))
        else:
            seq = int(r['unit_key'].split(':')[3])
            benches_by_seq[seq] = {'row': r, 'res': rj}

    # Verify exact [1-5/10] -> [1-3/10], [4-5/10] and [6-10/10] -> [6-8/10], [9-10/10] slices.
    slices_seen = {
        (rj['cur_seq'], rj['split_depth'], rj['slice_start'], rj['slice_end'], rj['layer_total'], rj['is_retest'], r['parent_unit_key'])
        for r, rj in builds
    }
    by_seq = {rj['cur_seq']: (r, rj) for r, rj in builds}

    # First root batch: [1-5/10] depth 1, empty parent_unit_key
    r1, j1 = by_seq[1]
    assert (j1['slice_start'], j1['slice_end'], j1['layer_total'], j1['split_depth']) == (1, 5, 10, 1)
    assert r1['parent_unit_key'] == ''
    assert benches_by_seq[1]['row']['parent_unit_key'] == r1['unit_key']
    assert benches_by_seq[1]['res']['outcome'] == 'SPLIT'

    # Children of [1-5/10] are [1-3/10] (PASS) and [4-5/10] (SPLIT) pointing directly to r1['unit_key'].
    child_1 = [(r, j) for r, j in builds if r['parent_unit_key'] == r1['unit_key']]
    assert [
        (j['slice_start'], j['slice_end'], j['layer_total'], j['split_depth'])
        for _, j in child_1
    ] == [(1, 3, 10, 2), (4, 5, 10, 2)]

    # Both f04 retests are siblings pointing directly to the original NEEDS_FIX build of f04.
    f04_orig_builds = [
        (r, j) for r, j in builds
        if j['batch'] == ['src/f04.f90'] and not j['is_retest']
    ]
    assert len(f04_orig_builds) == 1
    f04_orig_row, _ = f04_orig_builds[0]
    f04_retests = [
        (r, j) for r, j in builds
        if j['batch'] == ['src/f04.f90'] and j['is_retest']
    ]
    assert len(f04_retests) == 2
    assert all(r['parent_unit_key'] == f04_orig_row['unit_key'] for r, _ in f04_retests)
    assert all(j['slice_start'] == 4 and j['slice_end'] == 4 for _, j in f04_retests)
    assert [benches_by_seq[j['cur_seq']]['res']['outcome'] for _, j in f04_retests] == [
        'NEEDS_FIX', 'PASS',
    ]

    # Second root slice [6-10/10] splits into [6-8/10] and [9-10/10]
    second_roots = [
        (r, j) for r, j in builds
        if j['slice_start'] == 6 and j['slice_end'] == 10 and j['split_depth'] == 1
    ]
    assert len(second_roots) == 1
    r_root2, _ = second_roots[0]
    assert r_root2['parent_unit_key'] == ''
    child_2 = [(r, j) for r, j in builds if r['parent_unit_key'] == r_root2['unit_key']]
    assert [
        (j['slice_start'], j['slice_end'], j['layer_total'], j['split_depth'])
        for _, j in child_2
    ] == [(6, 8, 10, 2), (9, 10, 10, 2)]

    # Sanity: every bench links to its build.
    for seq, info in benches_by_seq.items():
        assert info['row']['parent_unit_key'] == by_seq[seq][0]['unit_key']
    assert slices_seen

    # Cross-workflow --resume guard clears parent_unit_key pointing to a prior workflow.
    with Store(db_path) as s:
        s.bisect.save(
            'demo',
            {
                'clean': set(),
                'suspect': ['src/f01.f90'],
                'bad': set(),
                'pending': [],
                'batch_queue': [(['src/f01.f90'], 2, 1)],
                'batch_meta': [{
                    'parent_unit_key': r1['unit_key'],
                    'retest_anchor_uk': r1['unit_key'],
                    'layer': 0,
                    'layer_total': 10,
                    'slice_start': 1,
                    'slice_end': 1,
                    'split_depth': 2,
                    'is_retest': True,
                }],
                'layer_queue': [],
                'timeout_retried': set(),
                'cur_converted': None,
                'bisect_log_seq': 50,
                'all_cpp_probe_passed': False,
            },
        )
    monkeypatch.setattr(
        bisect_activities,
        '_activity_meta',
        lambda: ('wf-bisect-resumed', 'run-2', 1),
    )
    monkeypatch.setattr(
        orch_unit,
        '_activity_meta',
        lambda: ('wf-bisect-resumed', 'run-2', 1),
    )
    resumed_build = bisect_activities.u_bisect_batch_build(
        BisectBatchBuildInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            batch_size=2,
        )
    )
    assert resumed_build.parent_unit_key == ''
    assert resumed_build.retest_anchor_uk == ''
    with Store(db_path) as s:
        row51 = s.conn.execute(
            'SELECT parent_unit_key FROM units WHERE unit_key = ?',
            (resumed_build.unit_key,),
        ).fetchone()
        assert row51[0] == ''
