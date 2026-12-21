"""Tests for checkpoint-refreshed JSON flow control and optional u_tdd_code_review."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import uuid

import pytest
from temporalio import activity
from temporalio.worker import Worker

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
_UTIL = _SCRIPTS_V2 / 'util'
for _p in (str(_SCRIPTS_V2), str(_UTIL)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from edd import agent as agent_mod  # noqa: E402
from edd import config as edd_config  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import store as store_mod  # noqa: E402
from edd import todo_v2  # noqa: E402
from orch.client import connect_client, server_down, server_up, start_workflow  # noqa: E402
from orch.signals import DEFAULT_TASK_QUEUE, WorkflowStatus  # noqa: E402
from orch.tdd_activities import (  # noqa: E402
    u_tdd_code_review,
    u_tdd_select_entry,
)
from orch.tdd_types import (  # noqa: E402
    ACT_TDD_AGENT_FIX,
    ACT_TDD_CODE_REVIEW,
    ACT_TDD_COMMIT_SRC,
    ACT_TDD_FULL_REGRESSION,
    ACT_TDD_GIT_GUARD,
    ACT_TDD_REPAIR_TEST,
    ACT_TDD_SELECT_ENTRY,
    ACT_TDD_TARGETED_VERIFY,
    TddCodeReviewInput,
    TddCodeReviewResult,
    TddCommitInput,
    TddCommitResult,
    TddFixInput,
    TddFixResult,
    TddFullRegInput,
    TddGitGuardInput,
    TddGitGuardResult,
    TddRepairInput,
    TddRepairResult,
    TddSelectInput,
    TddSelectResult,
    TddTargetedVerifyInput,
    TddVerifyResult,
    TddWorkflowInput,
    TddWorkflowResult,
)
from orch.tdd_workflow import PAUSE_EXIT_CODE, TddWorkflow  # noqa: E402
from orch.unit import u_reconcile_crash, u_wf_lifecycle  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _init_repo(repo: Path) -> Path:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Tester'], check=True)
    (repo / 'src' / 'passes').mkdir(parents=True, exist_ok=True)
    (repo / 'src' / 'passes' / 'a.py').write_text('orig\n', encoding='utf-8')
    (repo / 'tests' / 'unit').mkdir(parents=True, exist_ok=True)
    (repo / 'tests' / 'unit' / 'test_a.py').write_text('def test_ok(): assert True\n', encoding='utf-8')
    (repo / 'configs').mkdir(parents=True, exist_ok=True)
    (repo / 'configs' / 'default_config.json').write_text(
        json.dumps({
            'prompt': {
                'tdd': ['fix {entry_id}'],
                'error_to_test': ['et {stem}'],
                'error_to_test_baseline': ['etb {stem}'],
                'codereview': [
                    'review {entry_id} files={files_changed} cause={root_cause}',
                ],
            },
            'agent': [{'name': 'claude', 'args': ['claude', '{prompt}']}],
            'agent_roles': {
                'default': 'claude',
                'error_to_test': 'claude',
                'tdd': 'claude',
                'repair_test_case': 'claude',
                'codereview': 'claude',
            },
            'flow': {
                'tdd': {
                    'codereview': {'enabled': False, 'max_rejects': 2},
                    'repair_test_case': {'enabled': True},
                },
                'edd': {'sweep_benchmark': False, 'runtime_mode': 'bisect'},
            },
        }),
        encoding='utf-8',
    )
    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)
    return repo


@pytest.fixture(autouse=True)
def _isolate_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


@pytest.fixture(scope='module')
def temporal_server():
    base = Path('/tmp/lane-g') / f'flow-ctl-srv-{os.getpid()}'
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


async def _run_tdd_wf(
    address: str,
    wf_input: TddWorkflowInput,
    activities: list,
    *,
    wf_id: str,
) -> TddWorkflowResult:
    client = await connect_client(address)
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='flow-ctl')
    acts = list(activities) + [u_reconcile_crash, u_wf_lifecycle]
    tq = f'{DEFAULT_TASK_QUEUE}-{uuid.uuid4().hex[:8]}'
    async with Worker(
        client,
        task_queue=tq,
        workflows=[TddWorkflow],
        activities=acts,
        activity_executor=executor,
    ):
        handle = await start_workflow(
            client,
            TddWorkflow.run,
            wf_input,
            workflow_id=wf_id,
            task_queue=tq,
        )
        raw = await handle.result()
        return TddWorkflowResult(**{
            k: v for k, v in raw.items() if k in TddWorkflowResult.__dataclass_fields__
        }) if isinstance(raw, dict) else raw


def test_flow_policy_loaders_read_active_config(tmp_path: Path) -> None:
    """load_tdd_flow_policy and load_edd_flow_policy read live config.json overrides."""
    assert edd_config.load_tdd_flow_policy(tmp_path) == {
        'codereview_enabled': False,
        'codereview_max_rejects': 2,
        'repair_test_case_enabled': True,
    }
    assert edd_config.load_edd_flow_policy(tmp_path) == {
        'sweep_benchmark': None,
        'runtime_mode': '',
    }

    (tmp_path / 'configs').mkdir()
    (tmp_path / 'configs' / 'default_config.json').write_text(
        json.dumps({
            'flow': {
                'tdd': {'codereview': {'enabled': False, 'max_rejects': 2}, 'repair_test_case': {'enabled': True}},
                'edd': {'sweep_benchmark': False, 'runtime_mode': 'bisect'},
            },
        }),
        encoding='utf-8',
    )
    (tmp_path / 'configs' / 'config.json').write_text(
        json.dumps({
            'flow': {
                'tdd': {'codereview': {'enabled': True}},
                'edd': {'sweep_benchmark': True},
            },
        }),
        encoding='utf-8',
    )
    # Sparse override: codereview.max_rejects=2, repair_test_case.enabled=True, and runtime_mode='bisect' inherit!
    assert edd_config.load_tdd_flow_policy(tmp_path) == {
        'codereview_enabled': True,
        'codereview_max_rejects': 2,
        'repair_test_case_enabled': True,
    }
    assert edd_config.load_edd_flow_policy(tmp_path) == {
        'sweep_benchmark': True,
        'runtime_mode': 'bisect',
    }


def test_u_tdd_code_review_approve_reject_and_readonly_guard(tmp_path: Path, monkeypatch) -> None:
    """u_tdd_code_review routes role='codereview', validates report, and rejects writes to src/tests."""
    repo = _init_repo(tmp_path / 'repo')
    db_path = tmp_path / 'state.db'
    with store_mod.Store(db_path) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_r', status='open', kind='unit', test='test_a')], updated='t0')

    seen_roles: list[str | None] = []

    def _approve_agent(prompt, label, root, agent=None, role=None, **kw):
        seen_roles.append(role)
        rpath = Path(root) / 'tdd_log' / 'gap_r_review.json'
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(
            json.dumps({
                'schema_version': 1,
                'id': 'gap_r',
                'verdict': 'approve',
                'blocking_issues': [],
                'summary': 'clean fix',
            }),
            encoding='utf-8',
        )
        return 0

    monkeypatch.setattr(agent_mod, 'run', _approve_agent)
    res_ok = u_tdd_code_review(
        TddCodeReviewInput(repo_root=str(repo), entry_id='gap_r', attempt=1, src_worktree_hash='h1', db_path=str(db_path)),
    )
    assert res_ok.approved is True
    assert res_ok.outcome == 'next'
    assert res_ok.agent == 'claude'
    assert seen_roles == ['codereview']
    assert not (repo / 'tdd_log' / 'gap_r_review.json').exists()

    def _dirty_agent(prompt, label, root, agent=None, role=None, **kw):
        (Path(root) / 'src' / 'passes' / 'a.py').write_text('mutated\n', encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _dirty_agent)
    res_dirty = u_tdd_code_review(
        TddCodeReviewInput(repo_root=str(repo), entry_id='gap_r', attempt=2, src_worktree_hash='h2', db_path=str(db_path)),
    )
    assert res_dirty.approved is False
    assert res_dirty.outcome == 'agent_failed'
    assert res_dirty.agent == 'claude'
    assert 'read-only' in res_dirty.reason
    assert 'halted without destructive rollback' in res_dirty.reason

    # Rejected/violating review must NOT lock out future retries of the same (entry, attempt, src_worktree_hash).
    res_retry = u_tdd_code_review(
        TddCodeReviewInput(repo_root=str(repo), entry_id='gap_r', attempt=2, src_worktree_hash='h2', db_path=str(db_path)),
    )
    assert res_retry.skipped is False
    assert res_retry.approved is False


def test_tdd_workflow_checkpoint_hot_toggles_codereview(tmp_path: Path, temporal_server: str) -> None:
    """Changing configs/config.json after entry 1 takes effect on entry 2 checkpoint and handles reject->approve."""
    repo = _init_repo(tmp_path / 'repo')
    db_path = tmp_path / 'state.db'
    with store_mod.Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_1', status='open', kind='unit', test='test_a'),
            todo_v2.Entry(id='gap_2', status='open', kind='unit', test='test_a'),
        ], updated='t0')

    # Initially codereview disabled -> entry 1 skips review, then flips config.json to enabled=true!
    local_cfg = repo / 'configs' / 'config.json'
    fix_hints: list[tuple[str, int, str]] = []
    review_calls: list[tuple[str, int]] = []

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def act_select(inp: TddSelectInput) -> TddSelectResult:
        return u_tdd_select_entry(inp)

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def act_fix(inp: TddFixInput) -> TddFixResult:
        fix_hints.append((inp.entry_id, inp.attempt, inp.supervisor_hint))
        return TddFixResult(
            outcome='next',
            conclusion='fixed',
            head_before=inp.head_before,
            report={'schema_version': 1, 'id': inp.entry_id, 'conclusion': 'fixed', 'root_cause': 'ok', 'files_changed': ['src/passes/a.py']},
            src_worktree_hash=f'src-{inp.entry_id}-{inp.attempt}',
            tests_worktree_hash='tst',
        )

    @activity.defn(name=ACT_TDD_GIT_GUARD)
    def act_guard(inp: TddGitGuardInput) -> TddGitGuardResult:
        return TddGitGuardResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_TARGETED_VERIFY)
    def act_targeted(inp: TddTargetedVerifyInput) -> TddVerifyResult:
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_CODE_REVIEW)
    def act_review(inp: TddCodeReviewInput) -> TddCodeReviewResult:
        review_calls.append((inp.entry_id, inp.attempt))
        if len(review_calls) == 1:
            return TddCodeReviewResult(
                approved=False,
                outcome='retry',
                verdict='reject',
                blocking_issues=['Move guard into authoritative table'],
                summary='needs fix',
                reason='Move guard into authoritative table',
            )
        return TddCodeReviewResult(approved=True, outcome='next', verdict='approve', summary='ok')

    @activity.defn(name=ACT_TDD_FULL_REGRESSION)
    def act_full(inp: TddFullRegInput) -> TddVerifyResult:
        return TddVerifyResult(passed=True, outcome='next', n_total=1, n_pass=1)

    @activity.defn(name=ACT_TDD_COMMIT_SRC)
    def act_commit(inp: TddCommitInput) -> TddCommitResult:
        with store_mod.Store(Path(inp.db_path)) as s:
            entries = s.todo.list_all()
            for e in entries:
                if e.id == inp.entry_id:
                    e.status = 'done'
            s.todo.replace_all(entries, updated='done')
        if inp.entry_id == 'gap_1':
            # Hot-enable codereview sparsely for the next checkpoint (everything else inherited)!
            local_cfg.write_text(
                json.dumps({'flow': {'tdd': {'codereview': {'enabled': True}}}}),
                encoding='utf-8',
            )
        return TddCommitResult(committed=True, marked_done=True, git_commit=f'c-{inp.entry_id}')

    res = asyncio.run(_run_tdd_wf(
        temporal_server,
        TddWorkflowInput(repo_root=str(repo), db_path=str(db_path), max_iterations=10),
        [act_select, act_fix, act_guard, act_targeted, act_review, act_full, act_commit],
        wf_id=f'test-flow-hot-toggle-{uuid.uuid4().hex[:8]}',
    ))
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.completed_entries == ['gap_1', 'gap_2']
    assert review_calls == [('gap_2', 1), ('gap_2', 2)]
    assert any('[codereview] Move guard into authoritative table' in h for _e, _a, h in fix_hints)


def test_tdd_workflow_pauses_when_repair_test_case_disabled(tmp_path: Path, temporal_server: str) -> None:
    """When flow.tdd.repair_test_case.enabled=false, need_help pauses cleanly instead of launching repair agent."""
    repo = _init_repo(tmp_path / 'repo')
    db_path = tmp_path / 'state.db'
    with store_mod.Store(db_path) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_h', status='open', kind='unit', test='test_a')], updated='t0')

    (repo / 'configs' / 'config.json').write_text(
        json.dumps({'flow': {'tdd': {'repair_test_case': {'enabled': False}}}}),
        encoding='utf-8',
    )

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def act_select(inp: TddSelectInput) -> TddSelectResult:
        return u_tdd_select_entry(inp)

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def act_fix(inp: TddFixInput) -> TddFixResult:
        return TddFixResult(outcome='need_help', conclusion='need_help', head_before=inp.head_before)

    @activity.defn(name=ACT_TDD_REPAIR_TEST)
    def act_repair(inp: TddRepairInput) -> TddRepairResult:
        raise AssertionError('u_tdd_repair_test should not be called when disabled')

    res = asyncio.run(_run_tdd_wf(
        temporal_server,
        TddWorkflowInput(repo_root=str(repo), db_path=str(db_path), max_iterations=5),
        [act_select, act_fix, act_repair],
        wf_id=f'test-flow-repair-disabled-{uuid.uuid4().hex[:8]}',
    ))
    assert res.status == WorkflowStatus.PAUSED.value
    assert res.exit_code == PAUSE_EXIT_CODE
    assert 'repair_test_case.enabled=false' in res.reason


def test_u_tdd_code_review_halts_non_destructively_and_saves_diff_on_violation(
    tmp_path: Path, monkeypatch
) -> None:
    """When codereview modifies src/ or tests/, halt and save diff without destructive rollback."""
    repo = _init_repo(tmp_path / 'repo')
    db_path = tmp_path / 'state.db'
    with store_mod.Store(db_path) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_r', status='open', kind='unit', test='test_a')], updated='t0')

    tracked_src = repo / 'src' / 'passes' / 'a.py'
    untracked_src = repo / 'src' / 'passes' / 'new_helper.py'
    tracked_src.write_text('# pre-review fix\nX = 42\n', encoding='utf-8')
    untracked_src.write_text('HELPER = 1\n', encoding='utf-8')

    def _corrupting_review(prompt, label, root, agent=None, role=None, **kw):
        tracked_src.write_text('pass\n', encoding='utf-8')
        untracked_src.unlink()
        (Path(root) / 'src' / 'passes' / 'stray.py').write_text('junk\n', encoding='utf-8')
        (Path(root) / 'tests' / 'unit' / 'stray_probe.f90').write_text('end\n', encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _corrupting_review)
    res = u_tdd_code_review(
        TddCodeReviewInput(repo_root=str(repo), entry_id='gap_r', attempt=1, src_worktree_hash='h1', db_path=str(db_path)),
    )
    assert res.approved is False
    assert res.outcome == 'agent_failed'
    assert 'read-only' in res.reason
    assert 'halted without destructive rollback' in res.reason
    # Non-destructive: no reset/checkout/unlink ran, diff saved under tdd_log/.
    assert (repo / 'src' / 'passes' / 'stray.py').exists()
    assert (repo / 'tests' / 'unit' / 'stray_probe.f90').exists()
    assert list((repo / 'tdd_log').glob('codereview_violation_gap_r_*.diff'))
