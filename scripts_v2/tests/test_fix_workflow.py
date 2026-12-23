"""Comprehensive tests for P5 fine-grained 10-unit ``FixWorkflow`` + ``TddWorkflow`` child.

Covers:
1. Happy path end-to-end on real SQLite-backed Temporal dev server:
   ``u_fix_begin`` -> ``u_et_agent`` -> 3 verifies -> ``u_et_commit_gap``
   (``ALForce-Unit:`` trailer + atomic ``Store.todo``) -> real ``TddWorkflow``
   child workflow -> ``u_et_verify_tdd`` -> ``u_reconvert_candidates``
   (triggered because ``src_tree_hash`` changed) -> ``u_fix_finalize_stem``.
2. ``extract_loop`` verify retry (C3): ``u_et_verify_fortran_safe`` fails on
   attempt 1, succeeds on attempt 2 -> ``u_fix_begin`` ran ONLY ONCE
   (``fix_attempts == 1``) and ``u_et_agent`` received ``verify_attempt=1``
   then ``verify_attempt=2``.
3. Budget exhaustion (``fix_attempts >= max_fix_attempts`` -> ``giveup``,
   0 agent calls) and ``extract_loop`` exhaustion -> ``u_et_check_extracted``
   (``giveup`` + ``_landing_status``).
4. Graceful ``request_stop`` right after ``u_et_commit_gap`` -> pauses with
   ``PAUSED`` BEFORE launching ``TddWorkflow``; resume jumps straight to
   ``TddWorkflow`` with 0 duplicate extractions/commits.
5. Signal forwarding: ``request_stop`` sent to ``FixWorkflow`` while child
   ``TddWorkflow`` is running forwards to child and pauses cleanly.
6. Crash window "gap committed with ``ALForce-Unit:`` trailer before
   ``units``/``todo`` recorded": ``u_reconcile_crash`` backfills ``units``
   from git trailer; resume skips ``u_et_agent`` & ``git commit``, registers
   ``todo``, and completes via ``TddWorkflow``.
7. ``src_tree_hash`` unchanged -> ``u_reconvert_candidates`` skips reconversion.
8. ``agent_failed`` fail-fast propagation (``fix_outcome='agent_failed'``,
   ``exit_code=75``).
9. Worker registration, CLI ``run fix``/``resume fix`` wiring, and ``F2C_FAIL``
   never-lands-WIP invariant.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from temporalio import activity
from temporalio.exceptions import CancelledError
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import agent as agent_mod  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import reconcile as reconcile_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import state as st  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd import verify as verify_mod  # noqa: E402
from edd.store import Store  # noqa: E402
from git_utils import git_commit, git_head  # noqa: E402
from orch.cli import _build_fix_input, _resolve_workflow_name, build_parser  # noqa: E402
from orch.client import (  # noqa: E402
    connect_client,
    server_down,
    server_up,
    signal_abort,
    signal_stop,
    start_workflow,
)
from orch.fix_activities import (  # noqa: E402
    FIX_ACTIVITIES,
    _cleanup_et_tests,
    _gap_test_fortran_files_in,
    u_et_check_extracted,
    u_et_verify_fortran_safe,
    u_et_verify_structure,
    u_et_verify_tdd,
    u_fix_begin,
    u_fix_finalize_stem,
)
from orch.fix_types import (  # noqa: E402
    EtCheckExtractedInput,
    EtVerifyFortranSafeInput,
    EtVerifyStructureInput,
    EtVerifyTddInput,
    FixBeginInput,
    FixFinalizeStemInput,
    FixWorkflowInput,
    FixWorkflowResult,
)
from util import check_tree_monotonic  # noqa: E402
from orch.fix_workflow import AGENT_EXIT_CODE, PAUSE_EXIT_CODE, FixWorkflow  # noqa: E402
from orch.signals import UnitStatus, WorkflowStatus  # noqa: E402
from orch.tdd_activities import TDD_ACTIVITIES  # noqa: E402
from orch.tdd_workflow import TddWorkflow  # noqa: E402
from orch.unit import (  # noqa: E402
    append_unit_trailer,
    find_commits_with_unit_trailer,
    reconcile_crash,
    u_wf_lifecycle,
)
from orch.worker import default_activities, default_workflows  # noqa: E402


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


def _init_fix_repo(repo: Path) -> tuple[Path, Path]:
    """Create a minimal git repo with src/, tests/, config.json, and corpus config."""
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Tester')

    src_file = repo / 'src' / 'passes' / 'a.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('x = 1\n', encoding='utf-8')

    tracked_test = repo / 'tests' / 'e2e_single' / 'existing.f'
    tracked_test.parent.mkdir(parents=True, exist_ok=True)
    tracked_test.write_text('      PROGRAM EXISTING\n      END\n', encoding='utf-8')

    (repo / 'config.json').write_text(
        json.dumps({
            'prompt': {
                'tdd': ['Fix {first_todo} ({entry_id})'],
                'error_to_test': ['Extract gap for {stem} ({subdir}): {fail_summary}'],
                'error_to_test_baseline': ['Extract baseline gap: {fail_summary} ({build_log})'],
            },
        }),
        encoding='utf-8',
    )

    target_dir = repo / 'build_demo'
    cpp_cand = target_dir / 'cpp_candidates'
    cpp_cand.mkdir(parents=True, exist_ok=True)
    (cpp_cand / '_pipeline_done').write_text('', encoding='utf-8')

    corpus_cfg = repo / 'demo_corpus.json'
    corpus_cfg.write_text(
        json.dumps({
            'name': 'demo',
            'target_dir': str(target_dir),
            'sources': [],
        }),
        encoding='utf-8',
    )

    (repo / '.gitignore').write_text(
        'build_*/\n.alforce/\ntdd_log/\nedd_log/\ndemo_corpus.json\n',
        encoding='utf-8',
    )

    _git(repo, 'add', '.gitignore', 'src/', 'tests/', 'config.json')
    _git(repo, 'commit', '-qm', 'base')
    return repo, corpus_cfg


def _write_tdd_report(
    root: Path,
    entry_id: str,
    *,
    conclusion: str = 'fixed',
    files: list[str] | None = None,
) -> Path:
    p = report_mod.report_path(root, entry_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        'schema_version': 1,
        'id': entry_id,
        'conclusion': conclusion,
        'root_cause': 'synthetic fix',
        'files_changed': ['src/passes/a.py'] if files is None else files,
        'verification': [{'command': 'pytest x', 'result': 'pass'}],
    }
    p.write_text(json.dumps(payload), encoding='utf-8')
    return p


@pytest.fixture(autouse=True)
def _isolate_build_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


@pytest.fixture(scope='module')
def temporal_server():
    """Start one SQLite-backed Temporal dev server under /tmp/lane-h/ for the module."""
    base = Path('/tmp/lane-h') / f'fix-wf-srv-{os.getpid()}'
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


async def _run_fix_wf(
    address: str,
    wf_input: FixWorkflowInput,
    *,
    wf_id: str,
    task_queue: str,
    activities: list[Any] | None = None,
    on_started: Any = None,
) -> FixWorkflowResult:
    client = await connect_client(address)
    executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix='fix-test')
    act_list = activities if activities is not None else [u_wf_lifecycle, *FIX_ACTIVITIES, *TDD_ACTIVITIES]
    worker = Worker(
        client,
        task_queue=task_queue,
        workflows=[FixWorkflow, TddWorkflow],
        activities=act_list,
        activity_executor=executor,
    )
    async with worker:
        handle = await start_workflow(
            client,
            FixWorkflow.run,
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


# ── 1. Happy path end-to-end ─────────────────────────────────────────────

def _passing_full_regression(*, jobs=None, todo_path=None):
    """Simulate successful reconciliation in the selected domain store."""
    with Store(todo_path) as s:
        for entry in s.todo.list_all():
            if entry.status == 'open':
                s.todo.mark_done(entry.id)
    return True


def test_fix_workflow_happy_path_end_to_end(temporal_server, tmp_path, monkeypatch):
    """Full E2E: u_fix_begin -> u_et_agent -> 3 verifies -> u_et_commit_gap
    (ALForce-Unit trailer + Store.todo) -> real TddWorkflow child ->
    u_et_verify_tdd -> u_reconvert_candidates (triggered by src_tree_hash
    change) -> u_fix_finalize_stem."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/foo.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    agent_calls: list[str] = []
    reconvert_calls: list[str] = []

    def fake_agent_run(prompt, desc, cwd, **kw):
        agent_calls.append(desc)
        if desc.startswith('error-to-test'):
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_demo_bug.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM GAP\n      PRINT *, 42\n      END\n', encoding='utf-8')
            return 0
        # TDD fixer modifies src/ and writes report
        src_f = Path(cwd) / 'src' / 'passes' / 'a.py'
        src_f.write_text('x = 2  # fixed\n', encoding='utf-8')
        _write_tdd_report(Path(cwd), 'gap_demo_bug', conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_reconvert(ctx, *args, **kwargs):
        reconvert_calls.append('reconvert')
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='foo.f',
        fail_status=st.STATE_DIFF,
        fail_details='output mismatch in foo',
        agent='claude',
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-happy-{os.getpid()}',
            task_queue=f'tq-fix-happy-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert res.et_entry_id == 'gap_demo_bug'
    assert res.reconverted is True
    assert reconvert_calls == ['reconvert']
    assert len(agent_calls) == 2  # 1 et_agent + 1 tdd_agent_fix

    # Verify ALForce-Unit trailers in git log (both gap commit and tdd commit)
    trailers = dict((ukey, sha) for sha, ukey in find_commits_with_unit_trailer(repo))
    assert f'fix:et_commit:{corpus}:{key}:1' in trailers
    assert 'tdd:commit:gap_demo_bug:1' in trailers

    # Verify Store state
    with Store(db_path) as s:
        assert s.stems.get_fix_attempt(corpus, key) == 1
        assert s.stems.get(corpus, key)['status'] == st.STATE_WIP
        entry = s.todo.get('gap_demo_bug')
        assert entry is not None and entry.status == 'done'


# ── 2. extract_loop verify retry (C3) ────────────────────────────────────

def test_fix_workflow_extract_loop_verify_retry_c3(temporal_server, tmp_path, monkeypatch):
    """u_et_verify_fortran_safe fails on attempt 1 ('/*'), succeeds on attempt 2:
    u_fix_begin ran ONLY ONCE (fix_attempts == 1) and u_et_agent saw
    verify_attempt=1 then verify_attempt=2 (with retry prompt note)."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/bar.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    et_prompts: list[str] = []

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            et_prompts.append(prompt)
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_retry_case.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            if len(et_prompts) == 1:
                # Attempt 1: contains unsafe '/*' -> fails u_et_verify_fortran_safe
                gap.write_text('C Source: dir/*.f\n      PROGRAM BAD\n      END\n', encoding='utf-8')
            else:
                # Attempt 2: clean Fortran
                gap.write_text('      PROGRAM GOOD\n      END\n', encoding='utf-8')
            return 0
        src_f = Path(cwd) / 'src' / 'passes' / 'a.py'
        src_f.write_text('x = 99\n', encoding='utf-8')
        _write_tdd_report(Path(cwd), 'gap_retry_case', conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='bar.f',
        fail_status=st.STATE_DIFF,
        max_verify_retries=3,
        max_fix_attempts=3,
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-retry-c3-{os.getpid()}',
            task_queue=f'tq-fix-retry-c3-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert res.et_entry_id == 'gap_retry_case'
    # C3: u_et_agent ran twice (verify_attempt 1 then 2), retry prompt appeared on attempt 2
    assert len(et_prompts) == 2
    assert '第2次尝试' not in et_prompts[0]
    assert '第2次尝试' in et_prompts[1]
    # C3: u_fix_begin ran ONLY ONCE -> fix_attempts == 1 (NOT 2!)
    with Store(db_path) as s:
        assert s.stems.get_fix_attempt(corpus, key) == 1


# ── 3. Budget exhaustion & extract_loop exhaustion ───────────────────────

def test_fix_workflow_budget_exhausted_gives_up_with_zero_agent_calls(
    temporal_server, tmp_path, monkeypatch
):
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/budget.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)
        s.stems.set_fix_attempt(corpus, key, 3)

    agent_calls: list[str] = []
    monkeypatch.setattr(agent_mod, 'run', lambda *a, **kw: agent_calls.append('called') or 0)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='budget.f',
        fail_status=st.STATE_DIFF,
        max_fix_attempts=3,
        fix_round=4,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-budget-{os.getpid()}',
            task_queue=f'tq-fix-budget-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'giveup'
    assert agent_calls == []


def test_fix_workflow_extract_loop_exhaustion_runs_check_extracted(
    temporal_server, tmp_path, monkeypatch
):
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/exhaust.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    attempts = {'n': 0}

    def fake_agent_run(prompt, desc, cwd, **kw):
        attempts['n'] += 1
        # Writes a gap test that never fails on alforce
        gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_never_fails.f'
        gap.parent.mkdir(parents=True, exist_ok=True)
        gap.write_text('      PROGRAM OK\n      END\n', encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: False)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='exhaust.f',
        fail_status=st.STATE_DIFF,
        max_verify_retries=2,
        max_fix_attempts=3,
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-exhaust-{os.getpid()}',
            task_queue=f'tq-fix-exhaust-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'giveup'
    assert attempts['n'] == 2
    assert not (repo / 'tests' / 'e2e_single' / 'gap_never_fails.f').exists()
    with Store(db_path) as s:
        assert s.stems.get(corpus, key)['status'] == st.STATE_WIP


# ── 4. Graceful request_stop right after u_et_commit_gap & resume ────────

def test_fix_workflow_stop_after_commit_gap_and_resume_skips_extraction(
    temporal_server, tmp_path, monkeypatch
):
    """request_stop right after u_et_commit_gap pauses BEFORE TddWorkflow;
    resuming launches TddWorkflow with 0 duplicate et_agent or git commits."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/pause_gap.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    et_calls = {'n': 0}
    tdd_calls = {'n': 0}
    commit_entered = threading.Event()
    commit_release = threading.Event()

    real_git_commit = git_commit

    def slow_gap_commit(cwd, paths, message, author=None):
        if 'fix:et_commit:' in message:
            commit_entered.set()
            commit_release.wait(timeout=10.0)
        return real_git_commit(cwd, paths, message, author=author)

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            et_calls['n'] += 1
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_pause_me.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM P\n      END\n', encoding='utf-8')
            return 0
        tdd_calls['n'] += 1
        src_f = Path(cwd) / 'src' / 'passes' / 'a.py'
        src_f.write_text('x = 7\n', encoding='utf-8')
        _write_tdd_report(Path(cwd), 'gap_pause_me', conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    import orch.fix_activities as fix_act_mod
    monkeypatch.setattr(fix_act_mod, 'git_commit', slow_gap_commit)
    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='pause_gap.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
    )

    async def stop_during_commit(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: commit_entered.wait(timeout=15.0))
        await signal_stop(client, handle.id, reason='pause after gap commit')
        commit_release.set()

    # Run 1: pauses immediately after u_et_commit_gap, BEFORE TddWorkflow
    res1 = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-pause-1-{os.getpid()}',
            task_queue=f'tq-fix-pause-1-{os.getpid()}',
            on_started=stop_during_commit,
        )
    )
    assert res1.status == WorkflowStatus.PAUSED.value
    assert res1.exit_code == PAUSE_EXIT_CODE
    assert res1.et_entry_id == 'gap_pause_me'
    assert et_calls['n'] == 1
    assert tdd_calls['n'] == 0  # TddWorkflow was NOT launched

    # Run 2 (resume): skips extraction & gap commit, runs TddWorkflow and completes
    commit_release.set()
    res2 = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-pause-2-{os.getpid()}',
            task_queue=f'tq-fix-pause-2-{os.getpid()}',
        )
    )
    assert res2.status == WorkflowStatus.COMPLETED.value
    assert res2.fix_outcome == 'done'
    assert res2.et_entry_id == 'gap_pause_me'
    assert et_calls['n'] == 1   # 0 duplicate extractions!
    assert tdd_calls['n'] == 1  # TddWorkflow ran once


# ── 5. Signal forwarding to running TddWorkflow child ────────────────────

def test_fix_workflow_forwards_request_stop_to_running_tdd_child(
    temporal_server, tmp_path, monkeypatch
):
    """request_stop sent to FixWorkflow while TddWorkflow child is in u_tdd_agent_fix
    is forwarded to the child so both pause cleanly."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/fwd_stop.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    tdd_entered = threading.Event()
    tdd_release = threading.Event()

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_fwd_stop.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM F\n      END\n', encoding='utf-8')
            return 0
        # Inside TddWorkflow's u_tdd_agent_fix
        tdd_entered.set()
        tdd_release.wait(timeout=15.0)
        # Write a retryable conclusion='not_fixed' so TddWorkflow hits its
        # clean-stop boundary right after u_tdd_agent_fix without committing.
        _write_tdd_report(Path(cwd), 'gap_fwd_stop', conclusion='not_fixed', files=[])
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='fwd_stop.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
    )

    async def stop_during_tdd_child(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: tdd_entered.wait(timeout=15.0))
        await signal_stop(client, handle.id, reason='stop during child tdd')
        tdd_release.set()

    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-fwd-stop-{os.getpid()}',
            task_queue=f'tq-fix-fwd-stop-{os.getpid()}',
            on_started=stop_during_tdd_child,
        )
    )

    assert res.status == WorkflowStatus.PAUSED.value
    assert res.fix_outcome == 'paused'
    assert res.exit_code == PAUSE_EXIT_CODE


# ── 6. Crash window: gap committed with ALForce-Unit trailer before Store ─

def test_fix_workflow_crash_window_backfill_skips_gap_commit(
    temporal_server, tmp_path, monkeypatch
):
    """Simulate crash AFTER git commit (with ALForce-Unit trailer) and BEFORE
    Store.tx(): u_reconcile_crash backfills units, then resume skips et_agent
    and git commit, registers todo, and completes via TddWorkflow."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/crash_gap.f'
    fix_round = 1
    commit_unit_key = f'fix:et_commit:{corpus}:{key}:{fix_round}'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    # Simulate the crash: gap test was committed to git with ALForce-Unit trailer,
    # but Store has NO units row and NO todo row.
    gap = repo / 'tests' / 'e2e_single' / 'gap_crashed_commit.f'
    gap.parent.mkdir(parents=True, exist_ok=True)
    gap.write_text('      PROGRAM CRASH\n      END\n', encoding='utf-8')
    msg = append_unit_trailer('gap: crashed commit', commit_unit_key)
    rc, _out = git_commit(repo, ['tests/e2e_single/gap_crashed_commit.f'], msg, author='Tester/claude')
    assert rc == 0

    commits_before = _git(repo, 'rev-list', '--count', 'HEAD').stdout.strip()

    # Run crash reconciliation -> backfills units[commit_unit_key] from git trailer
    rec = reconcile_crash(repo, db_path)
    assert commit_unit_key in rec['backfilled_units']
    with Store(db_path) as s:
        backfilled_row = s.units.get(commit_unit_key)
        assert backfilled_row is not None
        assert backfilled_row['status'] == UnitStatus.COMPLETED.value
        assert s.todo.get('gap_crashed_commit') is None  # not registered yet
        # Simulate that the crashed git commit & backfill happened earlier than
        # the resumed FixWorkflow run: enriching the row must preserve its
        # original completion timestamp rather than stamping a later wall clock
        # time ahead of subsequent workflow units.
        earlier_ts = '2026-01-01 00:00:00'
        with s.tx():
            s.conn.execute(
                'UPDATE units SET started = ?, finished = ? WHERE unit_key = ?',
                (earlier_ts, earlier_ts, commit_unit_key),
            )

    et_calls = {'n': 0}
    tdd_calls = {'n': 0}

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            et_calls['n'] += 1
            return 0
        tdd_calls['n'] += 1
        src_f = Path(cwd) / 'src' / 'passes' / 'a.py'
        src_f.write_text('x = 42\n', encoding='utf-8')
        _write_tdd_report(Path(cwd), 'gap_crashed_commit', conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='crash_gap.f',
        fail_status=st.STATE_DIFF,
        fix_round=fix_round,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-crash-resume-{os.getpid()}',
            task_queue=f'tq-fix-crash-resume-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert res.et_entry_id == 'gap_crashed_commit'
    assert et_calls['n'] == 0   # Extraction was NOT re-run!
    assert tdd_calls['n'] == 1  # TddWorkflow ran and fixed src/
    # Exactly 1 new commit (from TDD), NOT a duplicate gap commit
    commits_after = _git(repo, 'rev-list', '--count', 'HEAD').stdout.strip()
    assert int(commits_after) == int(commits_before) + 1
    with Store(db_path) as s:
        assert s.units.get(commit_unit_key)['finished'] == earlier_ts


# ── 7. src_tree_hash unchanged -> u_reconvert_candidates skips ───────────

def test_fix_workflow_skips_reconvert_when_src_tree_hash_unchanged(
    temporal_server, tmp_path, monkeypatch
):
    """When TDD finishes with verify_only (no src/ change), src_tree_hash is
    unchanged and u_reconvert_candidates skips reconversion."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/noop_src.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    reconvert_calls: list[str] = []

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_verify_only.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM VO\n      END\n', encoding='utf-8')
            return 0
        # verify_only report: empty files_changed, src/ untouched
        _write_tdd_report(Path(cwd), 'gap_verify_only', conclusion='fixed', files=[])
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', lambda *a, **kw: reconvert_calls.append('x') or True)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='noop_src.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-no-reconv-{os.getpid()}',
            task_queue=f'tq-fix-no-reconv-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert res.reconverted is False
    assert reconvert_calls == []


# ── 8. agent_failed fail-fast propagation ────────────────────────────────

def test_fix_workflow_agent_failed_propagates_fail_fast(
    temporal_server, tmp_path, monkeypatch
):
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/agent_err.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    def boom(*a, **kw):
        raise agent_mod.AgentCallFailed('rate limited')

    monkeypatch.setattr(agent_mod, 'run', boom)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='agent_err.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-agent-fail-{os.getpid()}',
            task_queue=f'tq-fix-agent-fail-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.FAILED.value
    assert res.fix_outcome == 'agent_failed'
    assert res.exit_code == AGENT_EXIT_CODE


# ── 9. Worker registration, CLI wiring, and F2C_FAIL invariant ───────────

def test_fix_worker_and_cli_wiring(tmp_path):
    assert FixWorkflow in default_workflows()
    acts = default_activities()
    for fn in FIX_ACTIVITIES:
        assert fn in acts

    parser = build_parser()
    args = parser.parse_args([
        'run', 'fix',
        '-c', str(tmp_path / 'cfg.json'),
        '--repo-root', str(tmp_path),
        '--corpus', 'demo',
        '--key', 'mis/foo.f',
        '--fail-status', 'DIFF',
        '--fix-round', '2',
        '--max-verify-retries', '4',
        '--max-fix-attempts', '5',
    ])
    assert _resolve_workflow_name(args) == 'FixWorkflow'
    finp = _build_fix_input(args)
    assert finp.corpus == 'demo'
    assert finp.key == 'mis/foo.f'
    assert finp.stem == 'foo.f'
    assert finp.fail_status == 'DIFF'
    assert finp.fix_round == 2
    assert finp.max_verify_retries == 4
    assert finp.max_fix_attempts == 5


def test_f2c_fail_phase_never_lands_wip(tmp_path):
    """F2C_FAIL stems must NEVER be promoted to WIP by finalize or check_extracted."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'src/json_file_module.F90'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_F2C_FAIL)

    fin = u_fix_finalize_stem(FixFinalizeStemInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        fail_status=st.STATE_F2C_FAIL,
        fix_round=1,
    ))
    assert fin.fix_outcome == 'done'
    assert fin.landed_status == ''

    chk = u_et_check_extracted(EtCheckExtractedInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        fail_status=st.STATE_F2C_FAIL,
        fix_round=1,
    ))
    assert chk.fix_outcome == 'giveup'
    assert chk.landed_status == ''

    with Store(db_path) as s:
        assert s.stems.get(corpus, key)['status'] == st.STATE_F2C_FAIL


def test_fix_workflow_abort_cancels_running_tdd_child(
    temporal_server, tmp_path, monkeypatch
):
    """abort sent to FixWorkflow while TddWorkflow child is active cancels
    the child and exits with WorkflowStatus.ABORTED."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/abort_child.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    tdd_entered = threading.Event()
    tdd_release = threading.Event()

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_abort_child.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM A\n      END\n', encoding='utf-8')
            return 0
        tdd_entered.set()
        on_hb = kw.get('on_heartbeat')
        deadline = 15.0
        elapsed = 0.0
        while elapsed < deadline and not tdd_release.is_set():
            if on_hb is not None:
                on_hb(type('HB', (), {'elapsed_s': elapsed, 'last_tool_call': None,
                                      'output_lines': 0, 'output_bytes': 0})())
            if activity.is_cancelled():
                raise CancelledError('activity cancelled by parent abort')
            tdd_release.wait(timeout=0.1)
            elapsed += 0.1
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='abort_child.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
        heartbeat_interval=0.2,
    )

    async def abort_during_child(client, handle):
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, lambda: tdd_entered.wait(timeout=15.0))
        await signal_abort(client, handle.id, reason='user abort during child')

    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-abort-child-{os.getpid()}',
            task_queue=f'tq-fix-abort-child-{os.getpid()}',
            on_started=abort_during_child,
        )
    )
    tdd_release.set()

    assert res.status == WorkflowStatus.ABORTED.value
    assert res.fix_outcome == 'aborted'
    assert res.exit_code == 1


def test_fix_workflow_resolves_corpus_without_default_split(
    temporal_server, tmp_path, monkeypatch
):
    """FixWorkflow started with corpus='' resolves corpus from config_path and
    propagates it to all downstream units and todo rows (never 'default')."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    key = 'mis/no_default.f'

    with Store(db_path) as s:
        s.stems.set_status('demo', key, st.STATE_DIFF)

    def fake_agent_run(prompt, desc, cwd, **kw):
        if desc.startswith('error-to-test'):
            gap = Path(cwd) / 'tests' / 'e2e_single' / 'gap_no_default.f'
            gap.parent.mkdir(parents=True, exist_ok=True)
            gap.write_text('      PROGRAM A\n      END\n', encoding='utf-8')
            return 0
        src = Path(cwd) / 'src' / 'passes' / 'a.py'
        src.write_text('OK = True\n', encoding='utf-8')
        _write_tdd_report(Path(cwd), 'gap_no_default', conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='',
        key=key,
        stem='no_default.f',
        fail_status=st.STATE_DIFF,
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-no-default-{os.getpid()}',
            task_queue=f'tq-fix-no-default-{os.getpid()}',
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'

    with Store(db_path) as s:
        unit_rows = s.conn.execute('SELECT unit_key, corpus FROM units').fetchall()
        todo_rows = s.conn.execute('SELECT id, corpus FROM todo').fetchall()

    assert unit_rows
    assert all(
        r['corpus'] not in ('default', '') and not str(r['corpus']).startswith('build_')
        for r in unit_rows
    ), unit_rows
    assert all(
        r['corpus'] not in ('default', '') and not str(r['corpus']).startswith('build_')
        for r in todo_rows
    ), todo_rows


def test_cli_build_inputs_resolve_corpus_and_stage(tmp_path):
    """_build_fix_input resolves corpus from --config when --corpus is omitted,
    and _build_tdd_input forwards --corpus and --stage."""
    from orch.cli import build_parser, _build_fix_input, _build_tdd_input

    cfg = tmp_path / 'f2c_sample.json'
    cfg.write_text(json.dumps({'target_dir': 'build_sample'}), encoding='utf-8')
    ap = build_parser()

    fix_args = ap.parse_args(['run', 'fix', '--config', str(cfg), '--key', 'a.f90'])
    fix_inp = _build_fix_input(fix_args)
    assert fix_inp.corpus == 'sample'
    assert fix_inp.corpus != 'default' and fix_inp.corpus != ''

    tdd_args = ap.parse_args([
        'run', 'tdd', '--entry', 'gap_x', '--corpus', 'sample', '--stage', 'build',
        '--supervisor-hint', 'check guards.py first',
    ])
    tdd_inp = _build_tdd_input(tdd_args)
    assert tdd_inp.corpus == 'sample'
    assert tdd_inp.stage == 'build'
    assert tdd_inp.supervisor_hint == 'check guards.py first'

    fix_hint_args = ap.parse_args([
        'run', 'fix', '--config', str(cfg), '--key', 'a.f90',
        '--supervisor-hint', 'inspect test_read.F directly',
    ])
    assert _build_fix_input(fix_hint_args).supervisor_hint == 'inspect test_read.F directly'


def test_supervisor_hint_injected_into_et_and_tdd_prompts(tmp_path, monkeypatch):
    from orch import fix_activities, tdd_activities
    from orch.tdd_types import TddFixInput
    from edd import agent as agent_mod, todo_v2

    long_summary = 'E' * 500
    et_prompt = fix_activities._build_et_prompt(
        tmp_path,
        stem='test_read',
        subdir='nf_test',
        fail_summary=long_summary,
        src_file='nf_test/test_read.F',
        build_log='build/pipeline.log',
        baseline=False,
        verify_attempt=1,
        supervisor_hint='Read source_program_builder.py first; do not ddmin',
    )
    assert et_prompt.startswith('## Supervisor 干预与定位提示\nRead source_program_builder.py first; do not ddmin\n\n')
    assert long_summary in et_prompt

    # Also verify baseline template formats cleanly against configs/config.json.
    et_base = fix_activities._build_et_prompt(
        tmp_path,
        stem='baseline',
        subdir='baseline',
        fail_summary='link error',
        src_file='',
        build_log='build/baseline.log',
        baseline=True,
        verify_attempt=1,
        supervisor_hint='Check linker logs first',
    )
    assert 'Check linker logs first' in et_base

    # TddFixInput.supervisor_hint is prepended to tdd prompt before calling agent_mod.run
    repo = tmp_path / 'tdd_hint_repo'
    repo.mkdir()
    db = tmp_path / 'tdd_hint.db'
    with Store(db) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_h', status='open', kind='unit')], updated='t0')
    seen_prompts: list[str] = []
    monkeypatch.setattr(tdd_activities.tdd_mod, 'build_task', lambda entry, r: f'TASK:{entry.id}')
    monkeypatch.setattr(agent_mod, 'run', lambda prompt, *a, **kw: (seen_prompts.append(prompt) or 0))
    monkeypatch.setattr(
        tdd_activities.report_mod,
        'validate_report_file',
        lambda *a, **kw: (
            {
                'schema_version': 1, 'id': 'gap_h', 'conclusion': 'fixed',
                'root_cause': 'ok', 'files_changed': ['src/x.py'], 'verification': [],
            },
            [],
        ),
    )
    res = tdd_activities.u_tdd_agent_fix(TddFixInput(
        repo_root=str(repo),
        db_path=str(db),
        entry_id='gap_h',
        attempt=1,
        supervisor_hint='Focus on guards.py line 300',
    ))
    assert res.outcome == 'next'
    assert seen_prompts == ['## Supervisor 干预与定位提示\nFocus on guards.py line 300\n\nTASK:gap_h']


def test_et_verify_structure_rejects_and_cleans_unit_gap_failing_ruff(tmp_path):
    """Unit gap tests that fail ruff (e.g. E741 `l = ...`) must be rejected
    before et_commit_gap so pre-commit never blocks commit after verify PASS."""
    if not shutil.which('ruff'):
        pytest.skip('ruff not installed')
    from orch.fix_activities import u_et_verify_structure
    from orch.fix_types import EtVerifyStructureInput

    repo, corpus_cfg = _init_fix_repo(tmp_path / 'ruff_repo')
    db = repo / '.alforce' / 'state.db'
    head_before = _git(repo, 'rev-parse', 'HEAD').stdout.strip()

    bad_test = repo / 'tests' / 'unit' / 'test_gap_bad_lint.py'
    bad_test.parent.mkdir(parents=True, exist_ok=True)
    bad_test.write_text('l = 1\n', encoding='utf-8')

    res = u_et_verify_structure(EtVerifyStructureInput(
        repo_root=str(repo),
        config_path=str(corpus_cfg),
        db_path=str(db),
        corpus='demo',
        key='foo.f90',
        fail_status='BUILD_FAIL',
        head_before=head_before,
        fix_round=1,
        verify_attempt=1,
    ))
    assert res.ok is False
    assert 'failed ruff check' in res.reason
    assert not bad_test.exists()


def test_et_commit_gap_cleans_up_files_on_git_commit_failure(tmp_path, monkeypatch):
    """When git_commit fails (e.g. pre-commit hook), u_et_commit_gap removes the
    un-committed gap test files so subsequent retries start clean."""
    from orch import fix_activities
    from orch.fix_types import EtCommitGapInput

    repo, corpus_cfg = _init_fix_repo(tmp_path / 'commit_fail_repo')
    db = repo / '.alforce' / 'state.db'
    gap_file = repo / 'tests' / 'unit' / 'test_gap_failing_hook.py'
    gap_file.parent.mkdir(parents=True, exist_ok=True)
    gap_file.write_text('def test_x():\n    assert False\n', encoding='utf-8')

    monkeypatch.setattr(fix_activities, 'git_commit', lambda *a, **kw: (1, 'pre-commit failed'))

    res = fix_activities.u_et_commit_gap(EtCommitGapInput(
        repo_root=str(repo),
        db_path=str(db),
        corpus='demo',
        key='foo.f90',
        stem='foo',
        fail_status='BUILD_FAIL',
        fix_round=1,
        et_tests={'unit': {'test_gap_failing_hook': 'tests/unit/test_gap_failing_hook.py'}},
    ))
    assert res.ok is False
    assert res.et_done is False
    assert not gap_file.exists()


def test_fix_workflow_multi_gap_tests_all_registered_and_fixed(temporal_server, tmp_path, monkeypatch):
    """When error-to-test creates multiple gap tests, u_et_commit_gap must register all of them
    and FixWorkflow must run TddWorkflow for every entry without false sibling-open regression fails."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/foo.f'

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)

    tdd_entries_seen: list[str] = []

    def fake_agent_run(prompt, desc, cwd, **kw):
        root_cwd = Path(cwd)
        if desc.startswith('error-to-test'):
            for name in ('gap_demo_alpha', 'gap_demo_beta'):
                gap = root_cwd / 'tests' / 'e2e_single' / f'{name}.f'
                gap.parent.mkdir(parents=True, exist_ok=True)
                gap.write_text(f'      PROGRAM {name.upper()}\n      PRINT *, 1\n      END\n', encoding='utf-8')
            return 0
        entry_id = desc.split('tdd fix ', 1)[1].strip()
        tdd_entries_seen.append(entry_id)
        src_f = root_cwd / 'src' / 'passes' / 'a.py'
        src_f.write_text(f'# fixed {entry_id}\n', encoding='utf-8')
        _write_tdd_report(root_cwd, entry_id, conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_full_reg(*, jobs=None, todo_path=None):
        with Store(todo_path) as s:
            entries = s.todo.list_all()
            if 'gap_demo_alpha' in tdd_entries_seen and 'gap_demo_beta' not in tdd_entries_seen:
                # Sibling gap_demo_beta has configs=[] before its own TDD run and gets
                # real failing config results during full regression; ignored_open_ids
                # must stop alpha's fullreg from falsely flagging beta as newly_broken.
                for e in entries:
                    if e.id == 'gap_demo_alpha':
                        s.todo.mark_done(e.id)
                    elif e.id == 'gap_demo_beta':
                        e.configs = ['i4_gfortran']
                        s.todo.upsert(e)
            else:
                for e in entries:
                    if e.status == 'open':
                        s.todo.mark_done(e.id)
        return True

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', fake_full_reg)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='foo.f',
        fail_status=st.STATE_DIFF,
        fail_details='output mismatch in foo',
        agent='claude',
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-multi-{os.getpid()}',
            task_queue=f'tq-fix-multi-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert tdd_entries_seen == ['gap_demo_alpha', 'gap_demo_beta']

    trailers = dict((ukey, sha) for sha, ukey in find_commits_with_unit_trailer(repo))
    assert f'fix:et_commit:{corpus}:{key}:1' in trailers
    assert 'tdd:commit:gap_demo_alpha:1' in trailers
    assert 'tdd:commit:gap_demo_beta:1' in trailers

    with Store(db_path) as s:
        assert [e.id for e in s.todo.list_all() if e.status == 'open'] == []
        for name in ('gap_demo_alpha', 'gap_demo_beta'):
            entry = s.todo.get(name)
            assert entry is not None and entry.status == 'done'
            assert entry.corpus == corpus


def test_et_verify_fortran_safe_handles_e2e_multi(tmp_path):
    """_gap_test_fortran_files_in + u_et_verify_fortran_safe must handle e2e_multi without tuple|set TypeError."""
    repo, _cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    multi_dir = repo / 'tests' / 'e2e_multi' / 'gap_multi_safe'
    multi_dir.mkdir(parents=True)
    (multi_dir / 'main.f90').write_text('program p\nend program p\n', encoding='utf-8')
    (multi_dir / 'helper.f').write_text('      subroutine s()\n      end\n', encoding='utf-8')
    (multi_dir / 'defs.inc').write_text('      integer :: x\n', encoding='utf-8')

    found = _gap_test_fortran_files_in(repo, 'e2e_multi', 'tests/e2e_multi/gap_multi_safe/')
    assert [p.name for p in found] == ['defs.inc', 'helper.f', 'main.f90']

    inp = EtVerifyFortranSafeInput(
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        key='app/main.f90',
        verify_attempt=1,
        fix_round=1,
        tests_worktree_hash='h1',
        et_tests={'e2e_multi': {'gap_multi_safe': 'tests/e2e_multi/gap_multi_safe/'}},
    )
    res_ok = u_et_verify_fortran_safe(inp)
    assert res_ok.ok is True

    (multi_dir / 'defs.inc').write_text('! bad comment /* breaks gfortran -cpp\n', encoding='utf-8')
    inp_bad = EtVerifyFortranSafeInput(
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        key='app/main.f90',
        verify_attempt=2,
        fix_round=1,
        tests_worktree_hash='h2',
        et_tests={'e2e_multi': {'gap_multi_safe': 'tests/e2e_multi/gap_multi_safe/'}},
    )
    res_bad = u_et_verify_fortran_safe(inp_bad)
    assert res_bad.ok is False
    assert '/*' in res_bad.reason


def test_cleanup_et_tests_never_deletes_tracked_files(tmp_path, monkeypatch):
    """_cleanup_et_tests removes only untracked candidates and preserves committed tests."""
    for k in list(os.environ):
        if k.startswith('GIT_'):
            monkeypatch.delenv(k, raising=False)
    repo, _cfg = _init_fix_repo(tmp_path / 'repo')
    tracked_dir = repo / 'tests' / 'e2e_multi' / 'gap_tracked'
    tracked_dir.mkdir(parents=True)
    tracked_file = tracked_dir / 'main.f90'
    tracked_file.write_text('program tracked\nend program tracked\n', encoding='utf-8')
    rc, out = git_commit(repo, ['tests/e2e_multi/gap_tracked/main.f90'], 'gap: tracked test')
    assert rc == 0, out

    extra_untracked = tracked_dir / 'extra.f90'
    extra_untracked.write_text('program extra\nend program extra\n', encoding='utf-8')
    bad_single = repo / 'tests' / 'e2e_single' / 'gap_bad.f90'
    bad_single.parent.mkdir(parents=True, exist_ok=True)
    bad_single.write_text('program bad\nend program bad\n', encoding='utf-8')

    _cleanup_et_tests(
        repo,
        {
            'e2e_multi': {'gap_tracked': 'tests/e2e_multi/gap_tracked/'},
            'e2e_single': {'gap_bad': 'tests/e2e_single/gap_bad.f90'},
        },
    )

    assert tracked_file.exists(), 'git-tracked file must never be deleted'
    assert not extra_untracked.exists()
    assert not bad_single.exists()


def test_cleanup_et_tests_prunes_deleted_todo_entries(tmp_path, monkeypatch):
    """_cleanup_et_tests deletes dangling todo entries for deleted candidates, keeps tracked ones."""
    from edd import store as store_mod, todo_v2

    for k in list(os.environ):
        if k.startswith('GIT_'):
            monkeypatch.delenv(k, raising=False)
    repo, _cfg = _init_fix_repo(tmp_path / 'repo_prune')
    db = repo / '.alforce' / 'state.db'

    tracked_test = repo / 'tests' / 'unit' / 'test_gap_kept_tracked.py'
    tracked_test.parent.mkdir(parents=True, exist_ok=True)
    tracked_test.write_text('def test_ok():\n    assert True\n', encoding='utf-8')
    rc, out = git_commit(repo, ['tests/unit/test_gap_kept_tracked.py'], 'gap: keep tracked')
    assert rc == 0, out

    rejected_test = repo / 'tests' / 'unit' / 'test_gap_rejected_candidate.py'
    rejected_test.write_text('def test_bad():\n    assert False\n', encoding='utf-8')

    with store_mod.Store(db) as s:
        s.todo.upsert(todo_v2.Entry(id='test_gap_kept_tracked', status='open', kind='unit', corpus='demo'))
        s.todo.upsert(todo_v2.Entry(id='test_gap_rejected_candidate', status='open', kind='unit', corpus='demo'))
        _cleanup_et_tests(
            repo,
            {
                'unit': {
                    'test_gap_kept_tracked': 'tests/unit/test_gap_kept_tracked.py',
                    'test_gap_rejected_candidate': 'tests/unit/test_gap_rejected_candidate.py',
                },
            },
            store=s,
        )
        assert tracked_test.exists()
        assert not rejected_test.exists()
        assert s.todo.get('test_gap_kept_tracked') is not None
        assert s.todo.get('test_gap_rejected_candidate') is None


def test_et_verify_structure_preserves_scripts_v2_and_script_authored_commits(
    tmp_path, monkeypatch
):
    """Concurrent scripts_v2 and Lurker/claude src/ commits after head_before must not be reset."""
    for k in list(os.environ):
        if k.startswith('GIT_'):
            monkeypatch.delenv(k, raising=False)
    repo, cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    head_before = git_head(repo)

    # 1) Bare-author commit touching only scripts_v2/
    sfile = repo / 'scripts_v2' / 'watch_note.py'
    sfile.parent.mkdir(parents=True, exist_ok=True)
    sfile.write_text('# note\n', encoding='utf-8')
    rc1, out1 = git_commit(repo, ['scripts_v2/watch_note.py'], 'feat(watch): note')
    assert rc1 == 0, out1

    # 2) Script-authored (Lurker/claude) commit touching src/
    src_f = repo / 'src' / 'runtime.h'
    src_f.parent.mkdir(parents=True, exist_ok=True)
    src_f.write_text('// fixed runtime\n', encoding='utf-8')
    rc2, out2 = git_commit(repo, ['src/runtime.h'], 'fix: gap_demo_prev', author='TestUser/claude')
    assert rc2 == 0, out2
    expected_head = git_head(repo)

    # 3) New untracked valid gap test created by current et_agent
    new_gap = repo / 'tests' / 'e2e_single' / 'gap_next_bug.f90'
    new_gap.parent.mkdir(parents=True, exist_ok=True)
    new_gap.write_text('program gap_next_bug\nend program gap_next_bug\n', encoding='utf-8')

    res = u_et_verify_structure(
        EtVerifyStructureInput(
            fail_status='DIFF',
            baseline=False,
            config_path=str(cfg),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            key='mis/bar.f',
            stem='bar.f',
            head_before=head_before,
            verify_attempt=1,
            fix_round=2,
        )
    )

    assert res.ok is True
    assert git_head(repo) == expected_head
    assert src_f.read_text(encoding='utf-8') == '// fixed runtime\n'
    assert res.test_names == ['gap_next_bug']


def test_fix_workflow_tdd_drains_preexisting_open_todo_before_exit(temporal_server, tmp_path, monkeypatch):
    """FixWorkflow's TddWorkflow child must drain every dispatchable open todo entry before exiting."""
    repo, corpus_cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'
    corpus = 'demo'
    key = 'mis/foo.f'

    pre = repo / 'tests' / 'e2e_single' / 'gap_preexisting.f'
    pre.parent.mkdir(parents=True, exist_ok=True)
    pre.write_text('      PROGRAM PRE\n      PRINT *, 1\n      END\n', encoding='utf-8')
    rc, out = git_commit(repo, ['tests/e2e_single/gap_preexisting.f'], 'gap: preexisting')
    assert rc == 0, out

    with Store(db_path) as s:
        s.stems.set_status(corpus, key, st.STATE_DIFF)
        s.todo.replace_all([
            todo_v2.Entry(
                id='gap_preexisting',
                status='open',
                kind='e2e_single',
                fail_type='DIFF',
                configs=['i4_gfortran'],
            ),
        ], updated='seed')

    tdd_entries_seen: list[str] = []

    def fake_agent_run(prompt, desc, cwd, **kw):
        root_cwd = Path(cwd)
        if desc.startswith('error-to-test'):
            gap = root_cwd / 'tests' / 'e2e_single' / 'gap_demo_new.f'
            gap.write_text('      PROGRAM DEMO\n      PRINT *, 2\n      END\n', encoding='utf-8')
            return 0
        entry_id = desc.split('tdd fix ', 1)[1].strip()
        tdd_entries_seen.append(entry_id)
        src_f = root_cwd / 'src' / 'passes' / 'a.py'
        src_f.write_text(f'# fixed {entry_id}\n', encoding='utf-8')
        _write_tdd_report(root_cwd, entry_id, conclusion='fixed', files=['src/passes/a.py'])
        return 0

    def fake_full_reg(*, jobs=None, todo_path=None):
        with Store(todo_path) as s:
            if tdd_entries_seen:
                s.todo.mark_done(tdd_entries_seen[-1])
        return True

    def fake_reconvert(ctx, *args, **kwargs):
        ctx.cpp_candidates.mkdir(parents=True, exist_ok=True)
        (ctx.cpp_candidates / '_pipeline_done').write_text('', encoding='utf-8')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent_run)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: a or 'claude')
    monkeypatch.setattr(verify_mod, 'verify_test_fails', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_test_passes_fortran', lambda tn: True)
    monkeypatch.setattr(verify_mod, 'verify_regression', lambda entry, jobs=16: True)
    monkeypatch.setattr(verify_mod, 'run_full_regression', fake_full_reg)
    monkeypatch.setattr(reconcile_mod, 'ensure_current', fake_reconvert)

    inp = FixWorkflowInput(
        config_path=str(corpus_cfg),
        repo_root=str(repo),
        db_path=str(db_path),
        corpus=corpus,
        key=key,
        stem='foo.f',
        fail_status=st.STATE_DIFF,
        fail_details='output mismatch in foo',
        agent='claude',
        fix_round=1,
    )
    res = asyncio.run(
        _run_fix_wf(
            temporal_server,
            inp,
            wf_id=f'fix-drain-{os.getpid()}',
            task_queue=f'tq-fix-drain-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.fix_outcome == 'done'
    assert set(tdd_entries_seen) == {'gap_preexisting', 'gap_demo_new'}
    with Store(db_path) as s:
        assert [e.id for e in s.todo.list_all() if e.status == 'open'] == []


def test_et_verify_tdd_rejects_remaining_open_todo(tmp_path):
    """u_et_verify_tdd must fail cleanly if another dispatchable open entry remains."""
    repo, _cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'

    gap_done = repo / 'tests' / 'e2e_single' / 'gap_done.f'
    gap_left = repo / 'tests' / 'e2e_single' / 'gap_leftover.f'
    gap_done.parent.mkdir(parents=True, exist_ok=True)
    gap_done.write_text('      PROGRAM D\n      END\n', encoding='utf-8')
    gap_left.write_text('      PROGRAM L\n      END\n', encoding='utf-8')

    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_done', status='done', kind='e2e_single'),
            todo_v2.Entry(
                id='gap_leftover',
                status='open',
                kind='e2e_single',
                fail_type='DIFF',
                configs=['i4_gfortran'],
            ),
        ], updated='seed')

    res = u_et_verify_tdd(
        EtVerifyTddInput(
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            key='mis/foo.f',
            et_entry_id='gap_done',
            et_entry_ids=['gap_done'],
            fix_round=1,
        )
    )

    assert res.ok is False
    assert res.fix_outcome == 'retry'
    assert 'gap_leftover' in res.reason


def test_et_verify_tdd_does_not_cache_failure(tmp_path):
    """u_et_verify_tdd must re-check todo rather than replaying a cached retry."""
    repo, _cfg = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'

    gap_file = repo / 'tests' / 'e2e_single' / 'gap_retry_entry.f'
    gap_file.parent.mkdir(parents=True, exist_ok=True)
    gap_file.write_text('      PROGRAM R\n      END\n', encoding='utf-8')
    _git(repo, 'add', 'tests/e2e_single/gap_retry_entry.f')
    _git(repo, 'commit', '-q', '-m', 'gap: seed test')

    with Store(db_path) as s:
        s.todo.replace_all([], updated='seed')

    inp = EtVerifyTddInput(
        repo_root=str(repo),
        db_path=str(db_path),
        corpus='demo',
        key='baseline/baseline',
        et_entry_id='gap_retry_entry',
        et_entry_ids=['gap_retry_entry'],
        fix_round=1,
    )
    res1 = u_et_verify_tdd(inp)
    assert res1.ok is False
    assert res1.fix_outcome == 'retry'
    assert 'not marked done' in res1.reason

    with Store(db_path) as s:
        s.todo.upsert(
            todo_v2.Entry(
                id='gap_retry_entry',
                status='done',
                kind='e2e_single',
                fail_type='BUILD_FAIL',
                corpus='demo',
            )
        )

    res2 = u_et_verify_tdd(inp)
    assert res2.ok is True
    assert res2.skipped is False
    assert res2.fix_outcome == 'done'


def test_fix_begin_marks_orphaned_et_commit_stale(tmp_path):
    """Cached fix:et_commit referencing missing todo rows must return stale, not replay."""
    repo, cfg_path = _init_fix_repo(tmp_path / 'repo')
    db_path = repo / '.alforce' / 'state.db'

    with Store(db_path) as s:
        s.units.start('fix:et_commit:demo:baseline/baseline:1', corpus='demo', kind='et_commit_gap')
        s.units.finish(
            'fix:et_commit:demo:baseline/baseline:1',
            status='completed',
            outcome='ok',
            result={'et_entry_id': 'orphan_gap', 'et_entry_ids': ['orphan_gap']},
        )

    res = u_fix_begin(
        FixBeginInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            key='baseline/baseline',
            stem='baseline',
            baseline=True,
            fail_status='BUILD_FAIL',
            fail_details='synthetic build error',
            max_fix_attempts=5,
            fix_round=1,
        )
    )
    assert res.et_already_committed is False
    assert res.failure_stale is True
    assert 'orphaned et_commit' in res.reason
    assert 'orphan_gap' in res.reason

    with Store(db_path) as s:
        s.units.start('tdd:commit:orphan_gap:1', corpus='demo', kind='tdd_commit')
        s.units.finish(
            'tdd:commit:orphan_gap:1',
            status='completed',
            outcome='ok',
            result={'committed': True, 'marked_done': True},
        )

    res2 = u_fix_begin(
        FixBeginInput(
            config_path=str(cfg_path),
            repo_root=str(repo),
            db_path=str(db_path),
            corpus='demo',
            key='baseline/baseline',
            stem='baseline',
            baseline=True,
            fail_status='BUILD_FAIL',
            fail_details='synthetic build error',
            max_fix_attempts=5,
            fix_round=1,
        )
    )
    assert res2.et_already_committed is False
    assert res2.failure_stale is True
    assert 'already settled via tdd:commit' in res2.reason

