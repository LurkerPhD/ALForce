"""Comprehensive tests for P4 fine-grained 7-unit ``TddWorkflow``.

Covers:
1. Hash helpers (``src_tree_hash``, ``worktree_hash``) in ``orch/unit.py``.
2. 1:1 TDD engine semantics: EXIT when no open entries, RETRY on guard/verify
   failure, ``max_iterations`` fuse, ``unit`` vs ``default`` targeted verify
   branch, ``verify_only`` path, ``need_help`` -> ``u_tdd_repair_test`` (both
   with and without ``need_help_src_fixed``), ``focus_entry_id`` mode, and
   CLI/worker registration.
3. Synthetic git-repo E2E with real 7 activities: ``ALForce-Unit:`` trailer,
   atomic ``Store.todo=done`` + ``Store.units=completed``, report deletion,
   and ``EventSink`` events.
4. Graceful stop: ``request_stop`` mid-``u_tdd_agent_fix`` finishes entry #1
   and pauses before entry #2 (0 killed subprocesses); ``request_stop`` on a
   failing attempt pauses immediately after rollback.
5. Crash recovery / fine-grained idempotency: crash in ``u_tdd_commit_src``
   after ``u_tdd_full_regression`` succeeds -> resume skips BOTH
   ``u_tdd_agent_fix`` AND ``u_tdd_full_regression`` (execution counts == 1).
6. ``abort`` mid-``u_tdd_agent_fix`` kills child + grandchild process group
   cleanly (0 orphans) and exits with ``WorkflowStatus.ABORTED``.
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
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from temporalio import activity
from temporalio.worker import Worker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import agent as agent_mod  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import runner as runner_mod  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd import verify  # noqa: E402
from edd.store import Store  # noqa: E402
from orch.cli import _build_tdd_input, _resolve_workflow_name, build_parser  # noqa: E402
from orch.client import (  # noqa: E402
    connect_client,
    server_down,
    server_up,
    signal_abort,
    signal_stop,
    start_workflow,
)
from orch.signals import UnitStatus, WorkflowStatus  # noqa: E402
from orch.tdd_activities import (  # noqa: E402
    TDD_ACTIVITIES,
    u_tdd_agent_fix,
    u_tdd_commit_src,
    u_tdd_full_regression,
    u_tdd_git_guard,
    u_tdd_repair_test,
    u_tdd_select_entry,
    u_tdd_targeted_verify,
)
from orch.tdd_types import (  # noqa: E402
    ACT_TDD_AGENT_FIX,
    ACT_TDD_COMMIT_SRC,
    ACT_TDD_FULL_REGRESSION,
    ACT_TDD_GIT_GUARD,
    ACT_TDD_SELECT_ENTRY,
    ACT_TDD_TARGETED_VERIFY,
    TddCommitInput,
    TddCommitResult,
    TddFixInput,
    TddFixResult,
    TddFullRegInput,
    TddGitGuardInput,
    TddGitGuardResult,
    TddSelectInput,
    TddSelectResult,
    TddTargetedVerifyInput,
    TddVerifyResult,
    TddWorkflowInput,
    TddWorkflowResult,
)
from orch.tdd_workflow import PAUSE_EXIT_CODE, TddWorkflow  # noqa: E402
from orch.unit import (  # noqa: E402
    find_commits_with_unit_trailer,
    run_unit,
    src_tree_hash,
    u_reconcile_crash,
    u_wf_lifecycle,
    worktree_hash,
)
from orch.worker import default_activities, default_workflows  # noqa: E402
from util import check_tree_monotonic  # noqa: E402


# ── Helpers & Fixtures ───────────────────────────────────────────────────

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


def _wait_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.05)
    return not _pid_alive(pid)


def _init_tdd_repo(repo: Path) -> Path:
    """Create a minimal git repo with src/, tests/, config.json, and repair skill."""
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Tester'], check=True)

    src_file = repo / 'src' / 'passes' / 'a.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('original\n', encoding='utf-8')

    test_file = repo / 'tests' / 'e2e_single' / 'gap_demo.f'
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text('      program demo\n      end\n', encoding='utf-8')

    docs_file = repo / 'docs' / 'readme.md'
    docs_file.parent.mkdir(parents=True, exist_ok=True)
    docs_file.write_text('# docs\n', encoding='utf-8')

    (repo / 'config.json').write_text(
        json.dumps({
            'prompt': {
                'tdd': [
                    'Fix {first_todo} ({entry_id})',
                    'Only modify src/',
                ],
            },
        }),
        encoding='utf-8',
    )
    skill = repo / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md'
    skill.parent.mkdir(parents=True, exist_ok=True)
    skill.write_text('# repair-test-case\nRepair only test infra.\n', encoding='utf-8')

    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)
    return repo


def _write_report(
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
        'root_cause': 'root cause',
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
    """Start one SQLite-backed Temporal dev server under /tmp/lane-g/ for the module."""
    base = Path('/tmp/lane-g') / f'tdd-wf-srv-{os.getpid()}'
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


async def _run_wf(
    address: str,
    wf_input: TddWorkflowInput,
    activities: list[Any],
    *,
    wf_id: str,
    task_queue: str,
    on_started: Any = None,
) -> TddWorkflowResult:
    client = await connect_client(address)
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix='tdd-test')
    acts = list(activities)
    has_reconcile = any(
        getattr(getattr(fn, '__temporal_activity_definition', None), 'name', None) == 'u_reconcile_crash'
        for fn in acts
    )
    if not has_reconcile:
        acts.append(u_reconcile_crash)
    has_lifecycle = any(
        getattr(getattr(fn, '__temporal_activity_definition', None), 'name', None) == 'u_wf_lifecycle'
        for fn in acts
    )
    if not has_lifecycle:
        acts.append(u_wf_lifecycle)
    worker = Worker(
        client,
        task_queue=task_queue,
        workflows=[TddWorkflow],
        activities=acts,
        activity_executor=executor,
    )
    async with worker:
        handle = await start_workflow(
            client,
            TddWorkflow.run,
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


# ── 1. Hash Helpers Tests ────────────────────────────────────────────────

def _passing_full_regression(*, jobs=None, todo_path=None):
    """Simulate successful reconciliation in the selected domain store."""
    with Store(todo_path) as s:
        for entry in s.todo.list_all():
            if entry.status == 'open':
                s.todo.mark_done(entry.id)
    return True


def test_src_tree_hash_and_worktree_hash(tmp_path):
    repo = _init_tdd_repo(tmp_path / 'repo')

    # Clean tree: deterministic hashes
    t0 = src_tree_hash(repo, 'src')
    w0 = worktree_hash(repo, 'src')
    assert len(t0) == 40
    assert len(w0) == 64
    assert src_tree_hash(repo, 'src') == t0
    assert worktree_hash(repo, 'src') == w0

    # Unrelated docs/ edit (uncommitted) does NOT change src hashes
    (repo / 'docs' / 'readme.md').write_text('# updated docs\n', encoding='utf-8')
    (repo / 'docs' / 'extra.md').write_text('new doc\n', encoding='utf-8')
    assert src_tree_hash(repo, 'src') == t0
    assert worktree_hash(repo, 'src') == w0

    # Unrelated docs/ commit does NOT change src hashes
    subprocess.run(['git', '-C', str(repo), 'add', 'docs'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'docs update'], check=True)
    assert src_tree_hash(repo, 'src') == t0
    assert worktree_hash(repo, 'src') == w0

    # Modified tracked file in src/: worktree_hash changes, src_tree_hash unchanged
    (repo / 'src' / 'passes' / 'a.py').write_text('modified\n', encoding='utf-8')
    w_mod = worktree_hash(repo, 'src')
    assert src_tree_hash(repo, 'src') == t0
    assert w_mod != w0

    # Untracked file in src/: worktree_hash changes again
    untracked = repo / 'src' / 'passes' / 'new_helper.py'
    untracked.write_text('x = 1\n', encoding='utf-8')
    w_untracked_1 = worktree_hash(repo, 'src')
    assert w_untracked_1 != w_mod
    untracked.write_text('x = 2\n', encoding='utf-8')
    w_untracked_2 = worktree_hash(repo, 'src')
    assert w_untracked_2 != w_untracked_1

    # After committing src/ changes, src_tree_hash changes
    subprocess.run(['git', '-C', str(repo), 'add', 'src'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'src update'], check=True)
    t1 = src_tree_hash(repo, 'src')
    assert t1 != t0
    assert len(t1) == 40


# ── 2. Worker & CLI Registration Tests ───────────────────────────────────

def test_worker_and_cli_wiring():
    assert TddWorkflow in default_workflows()
    acts = default_activities()
    for fn in TDD_ACTIVITIES:
        assert fn in acts

    ap = build_parser()
    for argv in (
        ['run', 'tdd', '--entry', 'gap_1', '--max-iterations', '5', '--wait'],
        ['resume', 'tdd', '--dry-run'],
    ):
        ns = ap.parse_args(argv)
        assert _resolve_workflow_name(ns) == 'TddWorkflow'
        inp = _build_tdd_input(ns)
        assert isinstance(inp, TddWorkflowInput)
        assert inp.agent == ''
        if '--entry' in argv:
            assert inp.focus_entry_id == 'gap_1'
            assert inp.max_iterations == 5

    with pytest.raises(SystemExit):
        ap.parse_args(['run', 'edd', '--agent', 'claude'])


# ── 3. Synthetic Git-Repo E2E (Real 7 Activities) ────────────────────────

def test_synthetic_git_repo_e2e_trailer_atomic_store_and_events(
    tmp_path, monkeypatch, temporal_server,
):
    repo = _init_tdd_repo(tmp_path / 'repo')
    db_path = tmp_path / 'state.db'

    entries = todo_v2.generate(
        {'gap_demo': {'configs': ['i8_gfortran'], 'fail_type': 'BUILD_FAIL', 'kind': 'e2e_single'}},
        [],
        None,
    )
    with Store(db_path) as s:
        s.todo.replace_all(entries)

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_demo'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(verify, 'verify_regression', lambda entry, **kw: True)
    monkeypatch.setattr(verify, 'run_full_regression', _passing_full_regression)

    def fake_agent(prompt, label, root_, **kw):
        (Path(root_) / 'src' / 'passes' / 'a.py').write_text('fixed by agent\n', encoding='utf-8')
        _write_report(Path(root_), 'gap_demo')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    wf_input = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
        max_iterations=5,
        deterministic_max_attempts=1,
    )
    res = asyncio.run(
        _run_wf(
            temporal_server,
            wf_input,
            TDD_ACTIVITIES,
            wf_id=f'test-tdd-e2e-{int(time.time() * 1000)}',
            task_queue=f'tq-e2e-{os.getpid()}',
        )
    )

    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.completed_entries == ['gap_demo']

    # Commit carries ALForce-Unit trailer
    trailers = find_commits_with_unit_trailer(repo)
    assert any(ukey == 'tdd:commit:gap_demo:1' for _, ukey in trailers)

    # Store.todo marked done atomically with Store.units completed
    with Store(db_path) as s:
        entry = s.todo.get('gap_demo')
        assert entry is not None and entry.status == 'done'
        commit_unit = s.units.get('tdd:commit:gap_demo:1')
        assert commit_unit is not None
        assert commit_unit['status'] == UnitStatus.COMPLETED.value
        assert commit_unit['git_commit']
        ev_kinds = {ev['kind'] for ev in s.events.query(limit=200)}
        assert 'unit.start' in ev_kinds
        assert 'unit.finish' in ev_kinds

    # Report file deleted after commit
    assert not report_mod.report_path(repo, 'gap_demo').exists()


# ── 4. 1:1 Engine Semantics Tests ────────────────────────────────────────

def test_engine_semantics_exit_retry_unit_verify_only_need_help_focus_and_fuse(
    tmp_path, monkeypatch, temporal_server,
):
    tq = f'tq-sem-{os.getpid()}'

    # (a) EXIT when no open entries
    repo_empty = _init_tdd_repo(tmp_path / 'empty')
    db_empty = tmp_path / 'empty.db'
    res_empty = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(repo_root=str(repo_empty), db_path=str(db_empty)),
            TDD_ACTIVITIES,
            wf_id=f'test-empty-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res_empty.status == WorkflowStatus.COMPLETED.value
    assert res_empty.completed_entries == []

    # (b) RETRY on guard/verify failure -> retries same entry without skipping
    calls = {'fix': 0, 'targeted': 0}

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_retry(inp: TddSelectInput) -> TddSelectResult:
        if calls['targeted'] >= 2:
            return TddSelectResult(has_entry=False, outcome='exit')
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='e_retry',
            entry_kind='default', test_name='e_retry', head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_retry(inp: TddFixInput) -> TddFixResult:
        calls['fix'] += 1
        return TddFixResult(
            outcome='next', conclusion='fixed', head_before='abc',
            src_worktree_hash=f'h{calls["fix"]}', tests_worktree_hash='t0',
        )

    @activity.defn(name=ACT_TDD_GIT_GUARD)
    def guard_retry(inp: TddGitGuardInput) -> TddGitGuardResult:
        return TddGitGuardResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_TARGETED_VERIFY)
    def tgt_retry(inp: TddTargetedVerifyInput) -> TddVerifyResult:
        calls['targeted'] += 1
        if calls['targeted'] == 1:
            return TddVerifyResult(passed=False, outcome='retry', reason='fail once')
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_FULL_REGRESSION)
    def full_retry(inp: TddFullRegInput) -> TddVerifyResult:
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_COMMIT_SRC)
    def commit_retry(inp: TddCommitInput) -> TddCommitResult:
        return TddCommitResult(committed=True, marked_done=True, git_commit='deadbeef')

    res_retry = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(repo_root=str(tmp_path), max_iterations=5),
            [sel_retry, fix_retry, guard_retry, tgt_retry, full_retry, commit_retry],
            wf_id=f'test-retry-{int(time.time() * 1000)}',
            task_queue=f'{tq}-retry',
        )
    )
    assert res_retry.status == WorkflowStatus.COMPLETED.value
    assert calls['fix'] == 2
    assert calls['targeted'] == 2
    assert res_retry.completed_entries == ['e_retry']

    # (c) max_iterations dead-loop fuse
    fuse_calls = {'n': 0}

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_fuse(inp: TddSelectInput) -> TddSelectResult:
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='e_loop',
            entry_kind='default', test_name='e_loop', head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_fuse(inp: TddFixInput) -> TddFixResult:
        fuse_calls['n'] += 1
        return TddFixResult(outcome='retry', reason='bad report')

    res_fuse = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(repo_root=str(tmp_path), max_iterations=3),
            [sel_fuse, fix_fuse],
            wf_id=f'test-fuse-{int(time.time() * 1000)}',
            task_queue=f'{tq}-fuse',
        )
    )
    assert res_fuse.status == WorkflowStatus.COMPLETED.value
    assert res_fuse.max_iterations_reached is True
    assert fuse_calls['n'] == 3

    # (d) unit vs default branch + verify_only + focus_entry_id (real activities)
    repo_u = _init_tdd_repo(tmp_path / 'unit_repo')
    db_u = tmp_path / 'unit.db'
    with Store(db_u) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='u_demo', status='open', kind='unit', test='u_demo', fail_type='UNIT'),
            todo_v2.Entry(id='other_open', status='open', kind='e2e_single', fail_type='DIFF'),
        ])

    branch_seen = {'unit': 0, 'e2e': 0}
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['other_open'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(
        verify, 'verify_unit_test_passes',
        lambda tf: (branch_seen.__setitem__('unit', branch_seen['unit'] + 1) or True),
    )
    monkeypatch.setattr(
        verify, 'verify_regression',
        lambda e, **kw: (branch_seen.__setitem__('e2e', branch_seen['e2e'] + 1) or True),
    )
    def focused_regression(*, jobs, todo_path):
        with Store(todo_path) as s:
            s.todo.mark_done('u_demo')

    monkeypatch.setattr(verify, 'run_full_regression', focused_regression)
    # verify_only report: empty files_changed, no src/ edits
    monkeypatch.setattr(
        agent_mod, 'run',
        lambda prompt, label, root_, **kw: (_write_report(Path(root_), 'u_demo', files=[]) and 0),
    )

    res_focus = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(
                repo_root=str(repo_u),
                db_path=str(db_u),
                focus_entry_id='u_demo',
                max_iterations=5,
                deterministic_max_attempts=1,
            ),
            TDD_ACTIVITIES,
            wf_id=f'test-focus-unit-{int(time.time() * 1000)}',
            task_queue=f'{tq}-unit',
        )
    )
    assert res_focus.status == WorkflowStatus.COMPLETED.value
    assert res_focus.completed_entries == ['u_demo']
    assert branch_seen['unit'] == 1
    assert branch_seen['e2e'] == 0
    with Store(db_u) as s:
        assert s.todo.get('u_demo').status == 'done'
        # focus mode left other_open untouched!
        assert s.todo.get('other_open').status == 'open'


def test_need_help_dispatches_u_tdd_repair_test_both_modes(
    tmp_path, monkeypatch, temporal_server,
):
    # Mode 1: need_help_src_fixed=True -> commits src/ with trailer, repairs test,
    # verifies in SAME round (only 1 fixer call + 1 repair call)
    repo = _init_tdd_repo(tmp_path / 'nh_repo')
    db_path = tmp_path / 'nh.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                          fail_type='BUILD_FAIL', configs=['i4_gfortran']),
        ])

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_demo'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(verify, 'verify_regression', lambda entry, **kw: True)
    monkeypatch.setattr(verify, 'run_full_regression', _passing_full_regression)
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    agent_calls: list[str] = []

    def fake_agent(prompt, label, root_, **kw):
        agent_calls.append(label)
        root_p = Path(root_)
        if label.startswith('tdd fix'):
            (root_p / 'src' / 'passes' / 'a.py').write_text('src fixed before repair\n', encoding='utf-8')
            _write_report(root_p, 'gap_demo', conclusion='need_help')
        elif label.startswith('repair test case'):
            tfile = root_p / 'tests' / 'e2e_single' / 'gap_demo.f'
            tfile.write_text('      program demo_repaired\n      end\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(root_p), 'add', str(tfile)], check=True)
            subprocess.run(
                ['git', '-C', str(root_p), 'commit', '-qm', 'test: gap_demo — test-infra fix'],
                check=True,
            )
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent)

    res = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(
                repo_root=str(repo),
                db_path=str(db_path),
                max_iterations=5,
                deterministic_max_attempts=1,
            ),
            TDD_ACTIVITIES,
            wf_id=f'test-nh-srcfixed-{int(time.time() * 1000)}',
            task_queue=f'tq-nh-{os.getpid()}',
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    assert agent_calls == ['tdd fix gap_demo', 'repair test case gap_demo']
    trailers = find_commits_with_unit_trailer(repo)
    assert any(ukey == 'tdd:commit:gap_demo:1' for _, ukey in trailers)
    with Store(db_path) as s:
        assert s.todo.get('gap_demo').status == 'done'

    # Mode 2: need_help_src_fixed=False -> repairs test infra, returns 'retry',
    # then workflow loops for attempt #2 where fixer fixes src/ and succeeds!
    repo2 = _init_tdd_repo(tmp_path / 'nh_repo2')
    db_path2 = tmp_path / 'nh2.db'
    with Store(db_path2) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                          fail_type='BUILD_FAIL', configs=['i4_gfortran']),
        ])

    calls2: list[str] = []

    def fake_agent2(prompt, label, root_, **kw):
        calls2.append(label)
        root_p = Path(root_)
        if label.startswith('tdd fix'):
            if any(c.startswith('repair test case') for c in calls2):
                (root_p / 'src' / 'passes' / 'a.py').write_text('fixed after repair\n', encoding='utf-8')
                _write_report(root_p, 'gap_demo', conclusion='fixed')
            else:
                _write_report(root_p, 'gap_demo', conclusion='need_help')
        elif label.startswith('repair test case'):
            tfile = root_p / 'tests' / 'e2e_single' / 'gap_demo.f'
            tfile.write_text('      program demo_repaired2\n      end\n', encoding='utf-8')
            subprocess.run(['git', '-C', str(root_p), 'add', str(tfile)], check=True)
            subprocess.run(
                ['git', '-C', str(root_p), 'commit', '-qm', 'test: gap_demo — test-infra fix'],
                check=True,
            )
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent2)

    res2 = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(
                repo_root=str(repo2),
                db_path=str(db_path2),
                max_iterations=5,
                deterministic_max_attempts=1,
            ),
            TDD_ACTIVITIES,
            wf_id=f'test-nh-retry-{int(time.time() * 1000)}',
            task_queue=f'tq-nh2-{os.getpid()}',
        )
    )
    assert res2.status == WorkflowStatus.COMPLETED.value
    assert calls2 == [
        'tdd fix gap_demo',
        'repair test case gap_demo',
        'tdd fix gap_demo',
    ]
    trailers2 = find_commits_with_unit_trailer(repo2)
    assert any(ukey == 'tdd:commit:gap_demo:2' for _, ukey in trailers2)
    with Store(db_path2) as s:
        assert s.todo.get('gap_demo').status == 'done'


# ── 5. Graceful Stop Tests ───────────────────────────────────────────────

def test_graceful_stop_mid_agent_fix_and_on_failing_attempt(tmp_path, temporal_server):
    # Case A: request_stop mid-u_tdd_agent_fix lets entry #1 finish verify+commit,
    # then pauses cleanly before entry #2 (0 killed subprocesses).
    in_agent = threading.Event()
    proceed_agent = threading.Event()
    entries_remaining = ['entry_1', 'entry_2']
    executed: list[tuple[str, str]] = []

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_stop(inp: TddSelectInput) -> TddSelectResult:
        if not entries_remaining:
            return TddSelectResult(has_entry=False, outcome='exit')
        eid = entries_remaining[0]
        executed.append(('select', eid))
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id=eid,
            entry_kind='default', test_name=eid, head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_stop(inp: TddFixInput) -> TddFixResult:
        executed.append(('fix', inp.entry_id))
        in_agent.set()
        proceed_agent.wait(timeout=10.0)
        return TddFixResult(
            outcome='next', conclusion='fixed', head_before='abc',
            src_worktree_hash='s1', tests_worktree_hash='t1',
        )

    @activity.defn(name=ACT_TDD_GIT_GUARD)
    def guard_stop(inp: TddGitGuardInput) -> TddGitGuardResult:
        executed.append(('guard', inp.entry_id))
        return TddGitGuardResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_TARGETED_VERIFY)
    def tgt_stop(inp: TddTargetedVerifyInput) -> TddVerifyResult:
        executed.append(('targeted', inp.entry_id))
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_FULL_REGRESSION)
    def full_stop(inp: TddFullRegInput) -> TddVerifyResult:
        executed.append(('fullreg', inp.entry_id))
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_COMMIT_SRC)
    def commit_stop(inp: TddCommitInput) -> TddCommitResult:
        executed.append(('commit', inp.entry_id))
        entries_remaining.remove(inp.entry_id)
        return TddCommitResult(committed=True, marked_done=True, git_commit='abc123')

    async def _send_stop(client, handle):
        while not in_agent.is_set():
            await asyncio.sleep(0.02)
        await signal_stop(client, handle.id, reason='graceful pause test')
        snap = await handle.query('status')
        assert snap['status'] == WorkflowStatus.RUNNING.value
        assert snap['current_entry'] == 'entry_1'
        assert snap['current_unit'] == ACT_TDD_AGENT_FIX
        assert snap['stop_requested'] is True
        proceed_agent.set()

    res_a = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(repo_root=str(tmp_path), max_iterations=5),
            [sel_stop, fix_stop, guard_stop, tgt_stop, full_stop, commit_stop],
            wf_id=f'test-stop-a-{int(time.time() * 1000)}',
            task_queue=f'tq-stop-a-{os.getpid()}',
            on_started=_send_stop,
        )
    )
    assert res_a.status == WorkflowStatus.PAUSED.value
    assert res_a.exit_code == PAUSE_EXIT_CODE
    assert res_a.completed_entries == ['entry_1']
    assert entries_remaining == ['entry_2']
    assert ('select', 'entry_2') not in executed

    # Case B: request_stop during a FAILING attempt pauses immediately after rollback
    in_fail = threading.Event()
    proceed_fail = threading.Event()
    fail_attempts = {'n': 0}

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_fail_stop(inp: TddSelectInput) -> TddSelectResult:
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='entry_fail',
            entry_kind='default', test_name='entry_fail', head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_fail_stop(inp: TddFixInput) -> TddFixResult:
        fail_attempts['n'] += 1
        in_fail.set()
        proceed_fail.wait(timeout=10.0)
        return TddFixResult(outcome='retry', reason='invalid report')

    async def _send_stop_fail(client, handle):
        while not in_fail.is_set():
            await asyncio.sleep(0.02)
        await signal_stop(client, handle.id, reason='stop on fail')
        await asyncio.sleep(0.05)
        proceed_fail.set()

    res_b = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(repo_root=str(tmp_path), max_iterations=5),
            [sel_fail_stop, fix_fail_stop],
            wf_id=f'test-stop-b-{int(time.time() * 1000)}',
            task_queue=f'tq-stop-b-{os.getpid()}',
            on_started=_send_stop_fail,
        )
    )
    assert res_b.status == WorkflowStatus.PAUSED.value
    assert res_b.exit_code == PAUSE_EXIT_CODE
    assert fail_attempts['n'] == 1


# ── 6. Crash Recovery / Fine-Grained Idempotency Test ────────────────────

def test_crash_recovery_skips_agent_fix_and_full_regression_on_resume(
    tmp_path, monkeypatch, temporal_server,
):
    repo = _init_tdd_repo(tmp_path / 'crash_repo')
    db_path = tmp_path / 'crash.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                          fail_type='BUILD_FAIL', configs=['i4_gfortran']),
        ])

    counts = {'agent_fix': 0, 'targeted': 0, 'fullreg': 0, 'commit': 0}
    crash_commit = {'armed': True}

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_demo'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    def fake_agent(prompt, label, root_, **kw):
        counts['agent_fix'] += 1
        (Path(root_) / 'src' / 'passes' / 'a.py').write_text('fixed\n', encoding='utf-8')
        _write_report(Path(root_), 'gap_demo')
        return 0

    def fake_targeted(entry, **kw):
        counts['targeted'] += 1
        return True

    def fake_fullreg(**kw):
        counts['fullreg'] += 1
        return _passing_full_regression(**kw)

    monkeypatch.setattr(agent_mod, 'run', fake_agent)
    monkeypatch.setattr(verify, 'verify_regression', fake_targeted)
    monkeypatch.setattr(verify, 'run_full_regression', fake_fullreg)

    orig_commit_src = u_tdd_commit_src

    @activity.defn(name=ACT_TDD_COMMIT_SRC)
    def crashing_commit(inp: TddCommitInput) -> TddCommitResult:
        counts['commit'] += 1
        if crash_commit['armed']:
            crash_commit['armed'] = False
            raise RuntimeError('simulated worker crash during commit_src')
        return orig_commit_src(inp)

    acts = [
        u_tdd_select_entry,
        u_tdd_agent_fix,
        u_tdd_repair_test,
        u_tdd_git_guard,
        u_tdd_targeted_verify,
        u_tdd_full_regression,
        crashing_commit,
    ]
    tq = f'tq-crash-{os.getpid()}'
    wf_input = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
        max_iterations=5,
        deterministic_max_attempts=1,
    )

    # Run #1: crashes inside u_tdd_commit_src AFTER u_tdd_full_regression completed!
    with pytest.raises(Exception):
        asyncio.run(
            _run_wf(
                temporal_server,
                wf_input,
                acts,
                wf_id=f'test-crash-run1-{int(time.time() * 1000)}',
                task_queue=tq,
            )
        )
    assert counts['agent_fix'] == 1
    assert counts['targeted'] == 1
    assert counts['fullreg'] == 1
    assert counts['commit'] == 1

    # Run #2 (resume): MUST skip BOTH u_tdd_agent_fix AND u_tdd_full_regression!
    res2 = asyncio.run(
        _run_wf(
            temporal_server,
            wf_input,
            acts,
            wf_id=f'test-crash-run2-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res2.status == WorkflowStatus.COMPLETED.value
    assert res2.completed_entries == ['gap_demo']
    assert counts['agent_fix'] == 1, 'u_tdd_agent_fix must not re-run on resume'
    assert counts['targeted'] == 1, 'u_tdd_targeted_verify must not re-run on resume'
    assert counts['fullreg'] == 1, 'u_tdd_full_regression must not re-run on resume'
    assert counts['commit'] == 2


# ── 7. Abort Mid-Agent Subprocess Cleanup Test ───────────────────────────

def test_abort_mid_agent_fix_kills_process_group_zero_orphans(tmp_path, temporal_server):
    repo = _init_tdd_repo(tmp_path / 'abort_repo')
    db_path = tmp_path / 'abort.db'
    pids_file = tmp_path / 'pids.json'

    script = (
        'import json, os, subprocess, sys, time\n'
        'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])\n'
        f'open({str(pids_file)!r}, "w").write(json.dumps({{"child": os.getpid(), "grandchild": gc.pid}}))\n'
        'print("ready", flush=True)\n'
        'time.sleep(60)\n'
    )

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_abort(inp: TddSelectInput) -> TddSelectResult:
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='gap_abort',
            entry_kind='default', test_name='gap_abort', head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_abort(inp: TddFixInput) -> TddFixResult:
        def _body(handle):
            # Dirty a tracked file to verify salvage + rollback on abort
            (repo / 'src' / 'passes' / 'a.py').write_text('dirty before abort\n', encoding='utf-8')
            rc, _ = handle.run_subprocess(
                [sys.executable, '-c', script],
                heartbeat_interval=0.2,
                grace_s=1.0,
            )
            return {'outcome': 'next', 'rc': rc}

        run_unit(
            f'tdd:fix:{inp.entry_id}:{inp.attempt}',
            _body,
            kind='tdd_agent_fix',
            db_path=db_path,
            repo_root=repo,
            grace_s=1.0,
        )
        return TddFixResult(outcome='next')

    async def _send_abort(client, handle):
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if pids_file.is_file() and pids_file.read_text(encoding='utf-8').strip():
                break
            await asyncio.sleep(0.05)
        assert pids_file.is_file(), 'subprocess did not start in time'
        await signal_abort(client, handle.id, reason='abort test')

    res = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(
                repo_root=str(repo),
                db_path=str(db_path),
                heartbeat_interval=0.2,
                heartbeat_timeout=30.0,
            ),
            [sel_abort, fix_abort],
            wf_id=f'test-abort-{int(time.time() * 1000)}',
            task_queue=f'tq-abort-{os.getpid()}',
            on_started=_send_abort,
        )
    )

    assert res.status == WorkflowStatus.ABORTED.value
    pids = json.loads(pids_file.read_text(encoding='utf-8'))
    assert _wait_dead(pids['child'], timeout=5.0), f'child {pids["child"]} leaked'
    assert _wait_dead(pids['grandchild'], timeout=5.0), f'grandchild {pids["grandchild"]} leaked'
    # Dirty tracked file rolled back cleanly
    assert (repo / 'src' / 'passes' / 'a.py').read_text(encoding='utf-8') == 'original\n'


def test_standalone_tdd_workflow_reconciles_crashed_unit_idempotently(
    tmp_path, temporal_server,
):
    repo = _init_tdd_repo(tmp_path / 'reconcile_repo')
    db_path = tmp_path / 'state.db'

    with Store(db_path) as s:
        s.units.start(
            'tdd:fix:crashed_gap:1',
            workflow_id='TDD主流程-清空待修队列-1214_150000',
            kind='tdd_fix',
        )

    inp = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
    )
    tq = f'tq-tdd-reconcile-{os.getpid()}'

    res1 = asyncio.run(
        _run_wf(
            temporal_server,
            inp,
            TDD_ACTIVITIES,
            wf_id=f'test-tdd-reconcile-1-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res1.status == WorkflowStatus.COMPLETED.value
    assert res1.exit_code == 0

    with Store(db_path) as s:
        row1 = s.units.get('tdd:fix:crashed_gap:1')
    assert row1 is not None
    assert row1['status'] == UnitStatus.CRASHED.value
    assert json.loads(row1['result_json'] or '{}').get('reconciled_crash') is True

    # Re-running standalone TddWorkflow is idempotent on already-reconciled rows
    res2 = asyncio.run(
        _run_wf(
            temporal_server,
            inp,
            TDD_ACTIVITIES,
            wf_id=f'test-tdd-reconcile-2-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res2.status == WorkflowStatus.COMPLETED.value
    assert res2.exit_code == 0
    with Store(db_path) as s:
        row2 = s.units.get('tdd:fix:crashed_gap:1')
    assert row2 is not None
    assert row2['status'] == UnitStatus.CRASHED.value


def test_resolve_tdd_corpus_stage_inherits_from_todo_when_parented(tmp_path):
    from orch.tdd_activities import _resolve_tdd_corpus_stage
    db_path = tmp_path / 'state.db'
    with Store(db_path) as s:
        s.todo.upsert(todo_v2.Entry(
            id='gap_inherited',
            status='open',
            kind='e2e_single',
            corpus='build_netcdf_fortran',
            stage='build',
        ))
    # Child of Fix/EDD inherits from todo when explicit corpus is empty.
    assert _resolve_tdd_corpus_stage(
        db_path, 'gap_inherited', '', '', parent_workflow_id='fix-parent',
    ) == ('netcdf_fortran', 'build')
    # Standalone TDD without explicit corpus stays Global even if todo has corpus.
    assert _resolve_tdd_corpus_stage(db_path, 'gap_inherited', '', '') == ('', '')
    assert _resolve_tdd_corpus_stage(db_path, 'gap_inherited', 'explicit_c', 'runtime') == (
        'explicit_c', 'runtime',
    )


def test_resolve_tdd_corpus_stage_standalone_does_not_attach_to_unfinished_edd(tmp_path):
    from orch.tdd_activities import _resolve_tdd_corpus_stage
    db_path = tmp_path / 'state.db'
    with Store(db_path) as s:
        s.todo.upsert(todo_v2.Entry(
            id='test_existing_unit',
            status='open',
            kind='unit',
            corpus='',
            stage='',
        ))
        s.stems.set_status('wip_c', 'a.f90', 'TODO')
        s.units.start(
            'edd:convert:wip_c', workflow_id='wf1', corpus='wip_c', stage='convert',
            started='2026-12-15 01:00:00',
        )
        s.units.finish(
            'edd:convert:wip_c', status='completed', corpus='wip_c', stage='convert',
            finished='2026-12-15 01:05:00',
        )

    assert _resolve_tdd_corpus_stage(db_path, 'test_existing_unit', '', '') == ('', '')


def test_full_regression_rejects_newly_broken_other_test(tmp_path, monkeypatch):
    from orch import tdd_activities
    from edd import verify as verify_mod

    repo = _init_tdd_repo(tmp_path / 'reg_repo')
    db_path = tmp_path / 'selected.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_unit_test', status='done', kind='unit'),
        ], updated='t0')

    def _fake_fullreg(*, jobs=16, todo_path=None):
        assert todo_path == db_path
        with Store(todo_path) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                todo_v2.Entry(id='other_unit_test', status='open', kind='unit'),
            ], updated='t0')
        return True

    monkeypatch.setattr(verify_mod, 'run_full_regression', _fake_fullreg)
    res = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db_path),
        src_worktree_hash='s1',
        tests_worktree_hash='t1',
    ))
    assert res.passed is False
    assert res.outcome == 'retry'
    assert 'other_unit_test' in res.reason


def test_full_regression_rejects_untested_open_placeholder_and_new_config(
    tmp_path, monkeypatch,
):
    from orch import tdd_activities
    from edd import verify as verify_mod

    # 1) Fresh DB: untested placeholder open(configs=[]) fails after full regression
    repo1 = _init_tdd_repo(tmp_path / 'reg_repo1')
    db1 = tmp_path / 'fresh.db'
    with Store(db1) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_test', status='open', kind='e2e_single', configs=[]),
        ], updated='t0')

    def _fake_fresh(*, jobs=16, todo_path=None):
        with Store(todo_path) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                todo_v2.Entry(
                    id='other_test', status='open', kind='e2e_single',
                    configs=['gfortran_i4'], fail_type='FAIL',
                ),
            ], updated='t1')
        return True

    monkeypatch.setattr(verify_mod, 'run_full_regression', _fake_fresh)
    res1 = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target', entry_kind='unit',
        repo_root=str(repo1), db_path=str(db1),
        src_worktree_hash='s1', tests_worktree_hash='t1',
    ))
    assert res1.passed is False
    assert res1.outcome == 'retry'
    assert 'other_test' in res1.reason

    # 2) New failing config added to an already-open entry
    repo2 = _init_tdd_repo(tmp_path / 'reg_repo2')
    db2 = tmp_path / 'newcfg.db'
    with Store(db2) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_test', status='open', kind='e2e_single', configs=['ifort_i4']),
        ], updated='t0')

    def _fake_newcfg(*, jobs=16, todo_path=None):
        with Store(todo_path) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                todo_v2.Entry(
                    id='other_test', status='open', kind='e2e_single',
                    configs=['ifort_i4', 'gfortran_i4'], fail_type='FAIL',
                ),
            ], updated='t1')
        return True

    monkeypatch.setattr(verify_mod, 'run_full_regression', _fake_newcfg)
    res2 = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target', entry_kind='unit',
        repo_root=str(repo2), db_path=str(db2),
        src_worktree_hash='s2', tests_worktree_hash='t2',
    ))
    assert res2.passed is False
    assert res2.outcome == 'retry'
    assert 'other_test' in res2.reason

    # 3) Pre-existing failing config unchanged: entry_id passes -> accepted
    repo3 = _init_tdd_repo(tmp_path / 'reg_repo3')
    db3 = tmp_path / 'samecfg.db'
    with Store(db3) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_test', status='open', kind='e2e_single', configs=['ifort_i4']),
        ], updated='t0')

    def _fake_samecfg(*, jobs=16, todo_path=None):
        with Store(todo_path) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                todo_v2.Entry(id='other_test', status='open', kind='e2e_single', configs=['ifort_i4']),
            ], updated='t1')
        return True

    monkeypatch.setattr(verify_mod, 'run_full_regression', _fake_samecfg)
    res3 = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target', entry_kind='unit',
        repo_root=str(repo3), db_path=str(db3),
        src_worktree_hash='s3', tests_worktree_hash='t3',
    ))
    assert res3.passed is True
    assert res3.outcome == 'next'


def test_full_regression_rejects_pending(tmp_path, monkeypatch):
    from orch import tdd_activities
    from edd import verify as verify_mod

    repo = _init_tdd_repo(tmp_path / 'pending')
    db = tmp_path / 'pending.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='target', status='done', kind='unit'),
            todo_v2.Entry(id='untested', status='pending', kind='unit'),
        ], updated='t0')
    monkeypatch.setattr(verify_mod, 'run_full_regression', lambda **kwargs: None)
    result = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='target', entry_kind='unit', repo_root=str(repo), db_path=str(db),
        src_worktree_hash='src', tests_worktree_hash='tests',
    ))
    assert not result.passed and 'untested' in result.reason


def test_tdd_verify_activities_record_test_counts(tmp_path, monkeypatch):
    from orch import tdd_activities

    # 1) Full regression records n_total/n_pass/n_fail/n_skip/n_cases via verify._run_all
    repo1 = _init_tdd_repo(tmp_path / 'cnt_full')
    db1 = tmp_path / 'cnt_full.db'
    with Store(db1) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_a', status='open', kind='unit')], updated='t0')

    def _fake_run_all_full(tests=None, **kwargs):
        with Store(db1) as s:
            s.todo.replace_all([todo_v2.Entry(id='gap_a', status='done', kind='unit')], updated='t1')
        return [
            runner_mod.RunResult('gap_a', 'pytest', False, runner_mod.PASS),
            runner_mod.RunResult('case_b', 'gfortran', False, runner_mod.PASS),
            runner_mod.RunResult('case_b', 'ifort', False, runner_mod.SKIP),
        ]

    monkeypatch.setattr(verify, '_run_all', _fake_run_all_full)
    monkeypatch.setattr(verify, 'sync_todo_v2_from_results', lambda results, todo_path=None: None)
    res_full = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_a', entry_kind='unit',
        repo_root=str(repo1), db_path=str(db1),
        src_worktree_hash='s1', tests_worktree_hash='t1',
    ))
    assert res_full.passed is True
    assert res_full.n_total == 3
    assert res_full.n_pass == 2
    assert res_full.n_fail == 0
    assert res_full.n_skip == 1
    assert res_full.n_cases == 2
    with Store(db1) as s:
        stored = json.loads(s.units.get('tdd:fullreg:gap_a:s1:t1')['result_json'])
    assert stored['n_total'] == 3 and stored['n_pass'] == 2 and stored['n_cases'] == 2

    # 2) Targeted unit pytest parses summary line into counts
    repo2 = _init_tdd_repo(tmp_path / 'cnt_unit')
    db2 = tmp_path / 'cnt_unit.db'
    with Store(db2) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_u', status='open', kind='unit')], updated='t0')
    _real_run = subprocess.run
    monkeypatch.setattr(
        verify.subprocess,
        'run',
        lambda *a, **kw: (
            subprocess.CompletedProcess(a[0], 0, stdout='5 passed, 1 skipped in 0.12s\n', stderr='')
            if a and isinstance(a[0], (list, tuple)) and 'pytest' in a[0]
            else _real_run(*a, **kw)
        ),
    )
    res_unit = tdd_activities.u_tdd_targeted_verify(TddTargetedVerifyInput(
        entry_id='gap_u', entry_kind='unit', test_name='gap_u',
        repo_root=str(repo2), db_path=str(db2),
        src_worktree_hash='s2', tests_worktree_hash='t2',
    ))
    assert res_unit.passed is True
    assert res_unit.n_total == 6
    assert res_unit.n_pass == 5
    assert res_unit.n_skip == 1
    assert res_unit.n_fail == 0
    assert res_unit.n_cases == 6

    # 3) Targeted e2e verify_regression summarizes runner RunResults
    repo3 = _init_tdd_repo(tmp_path / 'cnt_e2e')
    db3 = tmp_path / 'cnt_e2e.db'
    with Store(db3) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_e', status='open', kind='e2e_single')], updated='t0')
    monkeypatch.setattr(
        verify,
        '_run_all',
        lambda tests, **kw: [
            runner_mod.RunResult('gap_e', 'gfortran', False, runner_mod.PASS),
            runner_mod.RunResult('gap_e', 'gfortran', True, runner_mod.PASS),
            runner_mod.RunResult('gap_e', 'ifort', False, runner_mod.PASS),
            runner_mod.RunResult('gap_e', 'ifort', True, runner_mod.PASS),
        ],
    )
    res_e2e = tdd_activities.u_tdd_targeted_verify(TddTargetedVerifyInput(
        entry_id='gap_e', entry_kind='default', test_name='gap_e',
        repo_root=str(repo3), db_path=str(db3),
        src_worktree_hash='s3', tests_worktree_hash='t3',
    ))
    assert res_e2e.passed is True
    assert res_e2e.n_total == 4
    assert res_e2e.n_pass == 4
    assert res_e2e.n_cases == 1

    # 4) Backwards compatibility: monkeypatch returning None leaves count fields None
    repo4 = _init_tdd_repo(tmp_path / 'cnt_legacy')
    db4 = tmp_path / 'cnt_legacy.db'
    with Store(db4) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_l', status='open', kind='unit')], updated='t0')
    monkeypatch.setattr(verify, 'run_full_regression', lambda **kw: (
        Store(db4).__enter__().todo.replace_all([todo_v2.Entry(id='gap_l', status='done', kind='unit')], updated='t1')
    ))
    res_leg = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_l', entry_kind='unit',
        repo_root=str(repo4), db_path=str(db4),
        src_worktree_hash='s4', tests_worktree_hash='t4',
    ))
    assert res_leg.passed is True
    assert res_leg.n_total is None and res_leg.n_pass is None


def test_full_regression_cached_failure_reopens_done_entry(tmp_path, monkeypatch):
    """Defensive guard: if run_unit replays a skipped failed result, reopen entry."""
    from orch import tdd_activities
    from orch.unit import UnitResult

    repo = _init_tdd_repo(tmp_path / 'cached_fail_repo')
    db = tmp_path / 'cached_fail.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='done', kind='unit'),
            todo_v2.Entry(id='other_case', status='open', kind='e2e_single',
                          fail_type='OTHER', configs=['i4_gfortran']),
        ], updated='t2')

    inp = TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='same_src_hash',
        tests_worktree_hash='same_tests_hash',
    )
    monkeypatch.setattr(
        tdd_activities,
        'run_unit',
        lambda unit_key, *_a, **_kw: UnitResult(
            unit_key=unit_key,
            status='completed',
            data={'passed': False, 'outcome': 'retry', 'reason': 'stale fail'},
            skipped=True,
        ),
    )
    res = u_tdd_full_regression(inp)
    assert res.skipped is True
    assert res.passed is False
    with Store(db) as s:
        assert s.todo.get('gap_target').status == 'open'


def test_full_regression_failed_cache_does_not_skip_within_same_workflow(tmp_path, monkeypatch):
    """Failed fullreg is re-run on retry within the same workflow; passing fullreg is skipped."""
    from orch import tdd_activities as tdd_act_mod, unit as unit_mod

    repo = _init_tdd_repo(tmp_path / 'fullreg_same_wf')
    db = tmp_path / 'fullreg_same_wf.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
        ], updated='t0')

    calls = {'n': 0}

    def _flaky_once(**kw):
        calls['n'] += 1
        with Store(db) as s:
            if calls['n'] == 1:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_target', status='open', kind='unit'),
                    todo_v2.Entry(id='other_case', status='open', kind='e2e_single',
                                  fail_type='OTHER', configs=['i4_gfortran']),
                ], updated='t1')
            else:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                    todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
                ], updated='t2')
                if isinstance(kw.get('passed_ids'), set):
                    kw['passed_ids'].add('gap_target')
        return True

    monkeypatch.setattr(verify, 'run_full_regression', _flaky_once)
    monkeypatch.setattr(tdd_act_mod, '_activity_meta', lambda: ('wf-same', 'r1', 1))
    monkeypatch.setattr(unit_mod, '_activity_meta', lambda: ('wf-same', 'r1', 1))
    inp = TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='src1',
        tests_worktree_hash='tst1',
        parent_workflow_id='parent-wf',
    )

    res1 = u_tdd_full_regression(inp)
    assert res1.skipped is False
    assert res1.passed is False
    assert calls['n'] == 1

    res2 = u_tdd_full_regression(inp)
    assert res2.skipped is False
    assert res2.passed is True
    assert calls['n'] == 2

    res3 = u_tdd_full_regression(inp)
    assert res3.skipped is True
    assert res3.passed is True
    assert calls['n'] == 2


def test_targeted_verify_failed_cache_does_not_skip_on_retry(tmp_path, monkeypatch):
    """Failed targeted verify is re-run on retry; passing targeted verify is skipped."""
    from orch import tdd_activities, unit as unit_mod

    repo = _init_tdd_repo(tmp_path / 'tgt_same_wf')
    db = tmp_path / 'tgt_same_wf.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_u', status='open', kind='unit'),
        ], updated='t0')

    calls = {'n': 0}

    def _flaky_unit(_path):
        calls['n'] += 1
        return calls['n'] >= 2

    monkeypatch.setattr(verify, 'verify_unit_test_passes', _flaky_unit)
    monkeypatch.setattr(tdd_activities, '_activity_meta', lambda: ('wf-same', 'r1', 1))
    monkeypatch.setattr(unit_mod, '_activity_meta', lambda: ('wf-same', 'r1', 1))
    inp = TddTargetedVerifyInput(
        entry_id='gap_u',
        entry_kind='unit',
        test_name='gap_u',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='src1',
        tests_worktree_hash='tst1',
        parent_workflow_id='parent-wf',
    )

    res1 = tdd_activities.u_tdd_targeted_verify(inp)
    assert res1.skipped is False
    assert res1.passed is False
    assert calls['n'] == 1

    res2 = tdd_activities.u_tdd_targeted_verify(inp)
    assert res2.skipped is False
    assert res2.passed is True
    assert calls['n'] == 2

    res3 = tdd_activities.u_tdd_targeted_verify(inp)
    assert res3.skipped is True
    assert res3.passed is True
    assert calls['n'] == 2


def test_tdd_workflow_drops_stale_supervisor_hint_on_retry_and_passes_regression_reason(
    tmp_path, monkeypatch, temporal_server,
):
    """Retry attempts drop initial supervisor_hint and receive the prior verification failure reason."""
    repo = _init_tdd_repo(tmp_path / 'hint_retry_repo')
    db_path = tmp_path / 'hint_retry.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single',
                          fail_type='BUILD_FAIL', configs=['i4_gfortran']),
        ])

    seen_prompts: list[str] = []
    call_idx = {'n': 0}

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_demo'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    def fake_agent(prompt, label, root_, **kw):
        seen_prompts.append(prompt)
        call_idx['n'] += 1
        (Path(root_) / 'src' / 'passes' / 'a.py').write_text(f'fix_v{call_idx["n"]}\n', encoding='utf-8')
        _write_report(Path(root_), 'gap_demo')
        return 0

    fullreg_calls = {'n': 0}

    def fake_fullreg(**kw):
        fullreg_calls['n'] += 1
        with Store(db_path) as s:
            if fullreg_calls['n'] == 1:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_demo', status='done', kind='e2e_single'),
                    todo_v2.Entry(id='other_case', status='open', kind='e2e_single',
                                  fail_type='OTHER', configs=['i4_gfortran']),
                ], updated='r1')
            else:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_demo', status='done', kind='e2e_single'),
                    todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
                ], updated='r2')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent)
    monkeypatch.setattr(verify, 'verify_regression', lambda entry, **kw: True)
    monkeypatch.setattr(verify, 'run_full_regression', fake_fullreg)

    acts = [
        u_tdd_select_entry,
        u_tdd_agent_fix,
        u_tdd_repair_test,
        u_tdd_git_guard,
        u_tdd_targeted_verify,
        u_tdd_full_regression,
        u_tdd_commit_src,
    ]
    tq = f'tq-hint-retry-{os.getpid()}'
    wf_input = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
        max_iterations=5,
        deterministic_max_attempts=1,
        supervisor_hint='initial hint only for round 1',
    )
    res = asyncio.run(
        _run_wf(
            temporal_server,
            wf_input,
            acts,
            wf_id=f'test-hint-retry-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.completed_entries == ['gap_demo']
    assert len(seen_prompts) == 2
    assert 'initial hint only for round 1' in seen_prompts[0]
    assert 'initial hint only for round 1' not in seen_prompts[1]
    assert 'other_case' in seen_prompts[1]



def test_full_regression_fail_fast_decisions(tmp_path, monkeypatch):
    """The gate stops after the first configuration that already rejects the fix.

    It must reject on the focused entry still failing, on a test that was not
    open in that configuration, and on a brand-new failure -- and must NOT
    reject on a failure the entry list already carried, or a blacklisted SKIP.
    """
    from edd import verify as verify_mod
    from orch import tdd_activities

    repo = _init_tdd_repo(tmp_path / 'ff_repo')
    db = tmp_path / 'ff.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_test', status='open', kind='e2e_single',
                          configs=['i4_ifort'], fail_type='DIFF'),
        ], updated='t0')

    decisions: list[bool] = []

    def _res(test, fc, status):
        return runner_mod.RunResult(test=test, fc=fc, int8=False, status=status)

    def _fake(*, jobs=None, todo_path=None, stop_after_config=None):
        assert stop_after_config is not None
        decisions.extend([
            stop_after_config([_res('other_test', 'ifort', 'DIFF')]),      # carried
            stop_after_config([_res('other_test', 'gfortran', 'DIFF')]),   # new config
            stop_after_config([_res('gap_target', 'ifort', 'DIFF')]),      # the entry
            stop_after_config([_res('brand_new', 'ifort', 'DIFF')]),       # new test
            stop_after_config([_res('other_test', 'gfortran', 'SKIP')]),   # blacklisted
            stop_after_config([_res('other_test', 'ifort', 'PASS')]),
        ])
        with Store(todo_path) as s:
            s.todo.mark_done('gap_target')
        return True

    monkeypatch.setattr(verify_mod, 'run_full_regression', _fake)
    res = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target', entry_kind='unit',
        repo_root=str(repo), db_path=str(db),
        src_worktree_hash='s', tests_worktree_hash='t',
    ))
    assert decisions == [False, True, True, True, False, False]
    assert res.passed is True


def test_run_full_regression_stops_early_and_merges_incrementally(monkeypatch):
    """An early stop merges what ran incrementally and reports it with False.

    An unrun configuration has no result; reading its absence as a pass (the
    full-suite sync) would close entries nothing verified.
    """
    from edd import verify as verify_mod

    seen: list[str] = []
    ran = [runner_mod.RunResult(test='t1', fc='ifort', int8=False, status='DIFF')]

    def _fake_run_all(tests, jobs=None, stop_after_config=None):
        assert tests is None
        seen.append('stop' if stop_after_config(ran) else 'go')
        return ran

    monkeypatch.setattr(verify_mod, '_run_all', _fake_run_all)
    monkeypatch.setattr(verify_mod, 'sync_todo_v2_incremental',
                        lambda results, todo_path=None: seen.append('incremental'))
    monkeypatch.setattr(verify_mod, 'sync_todo_v2_from_results',
                        lambda results, todo_path=None: seen.append('full'))

    assert verify_mod.run_full_regression(stop_after_config=lambda r: True) is False
    assert seen == ['stop', 'incremental']

    seen.clear()
    assert verify_mod.run_full_regression(stop_after_config=lambda r: False) is True
    assert seen == ['go', 'full']

    seen.clear()
    monkeypatch.setattr(verify_mod, '_run_all',
                        lambda tests, jobs=None: ran)
    assert verify_mod.run_full_regression() is True
    assert seen == ['full']


def test_tdd_workflow_prunes_completed_siblings_from_ignored_open_ids(
    tmp_path, monkeypatch, temporal_server,
):
    """Completed entries must be dropped from ignored_open_ids so later iterations catch regressions against them."""
    repo = _init_tdd_repo(tmp_path / 'prune_ignored_repo')
    db_path = tmp_path / 'prune_ignored.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_alpha', status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_gfortran']),
            todo_v2.Entry(id='gap_beta', status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_gfortran']),
        ])

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_alpha', 'gap_beta'])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    seen_ignored_per_call: list[tuple[str, list[str]]] = []

    def fake_agent(prompt, label, root_, **kw):
        eid = label.split('tdd fix ', 1)[1].strip()
        (Path(root_) / 'src' / 'passes' / 'a.py').write_text(f'# {eid} {len(seen_ignored_per_call)}\n', encoding='utf-8')
        _write_report(Path(root_), eid)
        return 0

    fullreg_n = {'n': 0}

    def fake_fullreg(**kw):
        fullreg_n['n'] += 1
        with Store(db_path) as s:
            if fullreg_n['n'] == 1:
                s.todo.mark_done('gap_alpha')
            elif fullreg_n['n'] == 2:
                # Fixing gap_beta broke already-completed gap_alpha.
                s.todo.mark_done('gap_beta')
                s.todo.upsert(todo_v2.Entry(
                    id='gap_alpha', status='open', kind='e2e_single',
                    fail_type='DIFF', configs=['i4_gfortran'],
                ))
            else:
                s.todo.mark_done('gap_alpha')
                s.todo.mark_done('gap_beta')
        return True

    monkeypatch.setattr(agent_mod, 'run', fake_agent)
    monkeypatch.setattr(verify, 'verify_regression', lambda entry, **kw: True)
    monkeypatch.setattr(verify, 'run_full_regression', fake_fullreg)

    orig_fullreg = u_tdd_full_regression

    @activity.defn(name='u_tdd_full_regression')
    def wrapped_fullreg(inp: TddFullRegInput) -> TddVerifyResult:
        seen_ignored_per_call.append((inp.entry_id, list(inp.ignored_open_ids)))
        return orig_fullreg(inp)

    acts = [
        u_tdd_select_entry,
        u_tdd_agent_fix,
        u_tdd_repair_test,
        u_tdd_git_guard,
        u_tdd_targeted_verify,
        wrapped_fullreg,
        u_tdd_commit_src,
    ]
    tq = f'tq-prune-ignored-{os.getpid()}'
    wf_input = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
        max_iterations=6,
        deterministic_max_attempts=1,
        ignored_open_ids=['gap_alpha', 'gap_beta'],
    )
    res = asyncio.run(
        _run_wf(
            temporal_server,
            wf_input,
            acts,
            wf_id=f'test-prune-ignored-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    # Iteration 1 (gap_alpha): gap_beta still ignored; iteration 2 (gap_beta): gap_alpha pruned!
    assert seen_ignored_per_call[0] == ('gap_alpha', ['gap_beta'])
    assert seen_ignored_per_call[1] == ('gap_beta', [])
    with Store(db_path) as s:
        assert [e.id for e in s.todo.list_all() if e.status == 'open'] == []


def test_tdd_commit_src_precommit_rejection_reopens_and_disables_stale_cache(tmp_path):
    """When pre-commit rejects src/ commit, todo stays open, report stays, and retry is not skipped."""
    repo = _init_tdd_repo(tmp_path / 'commit_reject_repo')
    db_path = tmp_path / 'commit_reject.db'
    entry_id = 'gap_demo'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id=entry_id, status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_gfortran']),
        ])

    hook = repo / '.git' / 'hooks' / 'pre-commit'
    hook.write_text('#!/bin/sh\necho "mypy error at line 42" >&2\nexit 1\n', encoding='utf-8')
    hook.chmod(0o755)

    (repo / 'src' / 'passes' / 'a.py').write_text('edited\n', encoding='utf-8')
    rpath = _write_report(repo, entry_id, files=['src/passes/a.py'])

    inp = TddCommitInput(
        repo_root=str(repo),
        entry_id=entry_id,
        attempt=1,
        report={'files_changed': ['src/passes/a.py']},
        db_path=str(db_path),
    )
    res1 = u_tdd_commit_src(inp)
    assert res1.committed is False
    assert res1.marked_done is False
    assert res1.skipped is False
    assert res1.report_removed is False
    assert 'mypy error at line 42' in res1.reason
    assert rpath.exists()
    assert 'edited' in (repo / 'src' / 'passes' / 'a.py').read_text(encoding='utf-8')

    unit_key = f'tdd:commit:{entry_id}:1'
    with Store(db_path) as s:
        entry = s.todo.get(entry_id)
        assert entry is not None and entry.status == 'open'
        unit = s.units.get(unit_key)
        assert unit is not None and unit['outcome'] == 'not_passed'

    # After fixing the pre-commit gate, calling u_tdd_commit_src with the same unit_key
    # must NOT replay the failed cached row and must commit cleanly.
    hook.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
    hook.chmod(0o755)
    res2 = u_tdd_commit_src(inp)
    assert res2.committed is True
    assert res2.marked_done is True
    assert res2.skipped is False
    assert res2.report_removed is True
    assert res2.git_commit
    assert not rpath.exists()
    with Store(db_path) as s:
        entry = s.todo.get(entry_id)
        assert entry is not None and entry.status == 'done'
        unit = s.units.get(unit_key)
        assert unit is not None and unit['outcome'] == 'ok'


def test_tdd_workflow_retries_when_commit_src_rejected(
    tmp_path, monkeypatch, temporal_server,
):
    """TddWorkflow injects commit failure reason and retries attempt+1 instead of exiting done."""
    repo = _init_tdd_repo(tmp_path / 'wf_commit_retry_repo')
    db_path = tmp_path / 'wf_commit_retry.db'
    entry_id = 'gap_demo'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id=entry_id, status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_gfortran']),
        ])

    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: [entry_id])
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(agent_mod, 'agent_name', lambda a=None: 'test-agent')

    seen_hints: list[str] = []

    def fake_agent(prompt, label, root_, **kw):
        seen_hints.append(prompt)
        (Path(root_) / 'src' / 'passes' / 'a.py').write_text(f'# attempt {len(seen_hints)}\n', encoding='utf-8')
        _write_report(Path(root_), entry_id)
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent)
    monkeypatch.setattr(verify, 'verify_regression', lambda entry, **kw: True)

    def fake_fullreg(**kw):
        with Store(db_path) as s:
            s.todo.mark_done(entry_id)
        return True

    monkeypatch.setattr(verify, 'run_full_regression', fake_fullreg)

    commit_calls = {'n': 0}

    @activity.defn(name='u_tdd_commit_src')
    def mock_commit(inp: TddCommitInput) -> TddCommitResult:
        commit_calls['n'] += 1
        if commit_calls['n'] == 1:
            with Store(db_path) as s:
                s.todo.mark_reopen(entry_id)
            return TddCommitResult(
                committed=False,
                marked_done=False,
                reason='pre-commit mypy failed',
            )
        with Store(db_path) as s:
            s.todo.mark_done(entry_id)
        return TddCommitResult(
            committed=True,
            marked_done=True,
            git_commit='deadbeef',
            report_removed=True,
        )

    acts = [
        u_tdd_select_entry,
        u_tdd_agent_fix,
        u_tdd_repair_test,
        u_tdd_git_guard,
        u_tdd_targeted_verify,
        u_tdd_full_regression,
        mock_commit,
    ]
    tq = f'tq-commit-retry-{os.getpid()}'
    wf_input = TddWorkflowInput(
        repo_root=str(repo),
        db_path=str(db_path),
        focus_entry_id=entry_id,
        max_iterations=4,
        deterministic_max_attempts=1,
    )
    res = asyncio.run(
        _run_wf(
            temporal_server,
            wf_input,
            acts,
            wf_id=f'test-commit-retry-{int(time.time() * 1000)}',
            task_queue=tq,
        )
    )
    assert res.status == WorkflowStatus.COMPLETED.value
    assert res.exit_code == 0
    assert res.completed_entries == [entry_id]
    assert len(seen_hints) == 2
    assert 'pre-commit mypy failed' in seen_hints[1]


def test_u_tdd_agent_fix_does_not_replay_when_src_worktree_changed(tmp_path, monkeypatch):
    """Cached tdd_agent_fix must not replay once src/ diff is discarded."""
    repo = _init_tdd_repo(tmp_path / 'fix_cache_repo')
    db_path = tmp_path / 'fix_cache.db'
    entry_id = 'gap_demo'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(
                id=entry_id,
                status='open',
                kind='e2e_single',
                fail_type='BUILD_FAIL',
                configs=['i4_gfortran'],
            ),
        ], updated='t0')

    calls = {'n': 0}

    def fake_agent(prompt, label, cwd, **_kw):
        calls['n'] += 1
        (repo / 'src' / 'passes' / 'a.py').write_text(
            f'fixed = {calls["n"]}\n',
            encoding='utf-8',
        )
        rpath = report_mod.report_path(repo, entry_id)
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(json.dumps({
            'schema_version': 1,
            'id': entry_id,
            'conclusion': 'fixed',
            'root_cause': 'ok',
            'files_changed': ['src/passes/a.py'],
            'verification': [{'command': 'test.py', 'result': 'pass', 'note': 'ok'}],
        }), encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', fake_agent)

    inp = TddFixInput(
        repo_root=str(repo),
        entry_id=entry_id,
        attempt=1,
        db_path=str(db_path),
    )
    res1 = u_tdd_agent_fix(inp)
    assert res1.skipped is False
    assert res1.outcome == 'next'
    assert calls['n'] == 1

    # Matching dirty src/ without a cross-workflow hint may replay cleanly.
    res2 = u_tdd_agent_fix(inp)
    assert res2.skipped is True
    assert calls['n'] == 1

    # Discarding src/ invalidates the cached result so a fresh run executes the agent.
    subprocess.run(['git', '-C', str(repo), 'checkout', '--', 'src/'], check=True)
    res3 = u_tdd_agent_fix(inp)
    assert res3.skipped is False
    assert res3.outcome == 'next'
    assert calls['n'] == 2


def test_full_regression_reports_newly_broken_before_pending(tmp_path, monkeypatch):
    repo = _init_tdd_repo(tmp_path / 'broken_before_pending')
    db = tmp_path / 'broken_before_pending.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
            todo_v2.Entry(id='leftover', status='done', kind='e2e_single'),
        ], updated='t0')

    def _break_and_leave_pending(**_kw):
        with Store(db) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                todo_v2.Entry(id='other_case', status='open', kind='e2e_single',
                              fail_type='OTHER', configs=['i4_gfortran']),
                todo_v2.Entry(id='leftover', status='pending', kind='e2e_single'),
            ], updated='t1')
        return True

    monkeypatch.setattr(verify, 'run_full_regression', _break_and_leave_pending)
    res = u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='src1',
        tests_worktree_hash='tst1',
        parent_workflow_id='wf-1',
    ))
    assert res.passed is False
    assert res.reason.startswith('full regression broke other test(s): other_case')


def test_full_regression_failed_cache_does_not_skip_across_workflows(tmp_path, monkeypatch):
    repo = _init_tdd_repo(tmp_path / 'fullreg_cross_wf')
    db = tmp_path / 'fullreg_cross_wf.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='unit'),
            todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
        ], updated='t0')

    calls = {'n': 0}

    def _flaky_once(**kw):
        calls['n'] += 1
        with Store(db) as s:
            if calls['n'] == 1:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_target', status='open', kind='unit'),
                    todo_v2.Entry(id='other_case', status='open', kind='e2e_single',
                                  fail_type='OTHER', configs=['i4_gfortran']),
                ], updated='t1')
            else:
                s.todo.replace_all([
                    todo_v2.Entry(id='gap_target', status='done', kind='unit'),
                    todo_v2.Entry(id='other_case', status='done', kind='e2e_single'),
                ], updated='t2')
                if isinstance(kw.get('passed_ids'), set):
                    kw['passed_ids'].add('gap_target')
        return True

    from orch import tdd_activities as tdd_act_mod, unit as unit_mod
    monkeypatch.setattr(verify, 'run_full_regression', _flaky_once)

    monkeypatch.setattr(tdd_act_mod, '_activity_meta', lambda: ('wf-1', 'r1', 1))
    monkeypatch.setattr(unit_mod, '_activity_meta', lambda: ('wf-1', 'r1', 1))
    res1 = u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='src1',
        tests_worktree_hash='tst1',
        parent_workflow_id='parent-wf',
    ))
    assert res1.passed is False
    assert calls['n'] == 1

    # Different workflow must NOT blindly replay cached failed regression from wf-1.
    monkeypatch.setattr(tdd_act_mod, '_activity_meta', lambda: ('wf-2', 'r2', 1))
    monkeypatch.setattr(unit_mod, '_activity_meta', lambda: ('wf-2', 'r2', 1))
    res2 = u_tdd_full_regression(TddFullRegInput(
        entry_id='gap_target',
        entry_kind='unit',
        repo_root=str(repo),
        db_path=str(db),
        src_worktree_hash='src1',
        tests_worktree_hash='tst1',
        parent_workflow_id='parent-wf',
    ))
    assert res2.skipped is False
    assert res2.passed is True
    assert calls['n'] == 2


def test_select_entry_captures_baseline_open_clean_vs_dirty(tmp_path):
    from orch import tdd_activities

    repo = _init_tdd_repo(tmp_path / 'sel_base')
    db = tmp_path / 'sel_base.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_focus', status='open', kind='unit'),
            todo_v2.Entry(
                id='gap_preexisting', status='open', kind='e2e_single',
                fail_type='DIFF', configs=['i8_ifort', 'i4_gfortran'],
            ),
            todo_v2.Entry(id='gap_done', status='done', kind='unit'),
        ], updated='t0')

    # Clean src/ records the open snapshot.
    res_clean = tdd_activities.u_tdd_select_entry(TddSelectInput(
        repo_root=str(repo),
        db_path=str(db),
        focus_entry_id='gap_focus',
        iteration=1,
        run_key='rk-clean',
    ))
    assert res_clean.has_entry is True
    assert res_clean.baseline_open_captured is True
    assert res_clean.baseline_open == {
        'gap_focus': [[], 'OTHER'],
        'gap_preexisting': [['i4_gfortran', 'i8_ifort'], 'DIFF'],
    }

    # Dirty src/ refuses to trust current todo open entries as baseline.
    src_file = repo / 'src' / 'foo.py'
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text('x = 2\n')
    res_dirty = tdd_activities.u_tdd_select_entry(TddSelectInput(
        repo_root=str(repo),
        db_path=str(db),
        focus_entry_id='gap_focus',
        iteration=2,
        run_key='rk-dirty',
    ))
    assert res_dirty.has_entry is True
    assert res_dirty.baseline_open_captured is True
    assert res_dirty.baseline_open == {}


def test_full_regression_uses_pinned_baseline_open_to_catch_dirty_sync(
    tmp_path, monkeypatch,
):
    from orch import tdd_activities

    repo = _init_tdd_repo(tmp_path / 'pinned_base')
    db = tmp_path / 'pinned_base.db'
    all_cfgs = ['i4_gfortran', 'i4_ifort', 'i8_gfortran', 'i8_ifort']
    # Simulate an agent running `test.py run gap_regressed` on dirty src/,
    # which already wrote all 4 failing configs into todo as open.
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_focus', status='open', kind='e2e_multi', fail_type='OTHER'),
            todo_v2.Entry(
                id='gap_regressed', status='open', kind='e2e_single',
                fail_type='DIFF', configs=all_cfgs,
            ),
        ], updated='t1')

    abort_flags: list[bool] = []

    def _fake_fullreg(
        *, jobs=16, todo_path=None, stop_after_config=None,
        keep_open_ids=None, passed_ids=None, **_kw,
    ):
        assert stop_after_config is not None
        abort = bool(stop_after_config([
            runner_mod.RunResult('gap_focus', 'ifort', False, runner_mod.PASS),
            runner_mod.RunResult('gap_regressed', 'ifort', False, runner_mod.DIFF),
        ]))
        abort_flags.append(abort)
        if passed_ids is not None:
            passed_ids.add('gap_focus')
        return not abort

    monkeypatch.setattr(verify, 'run_full_regression', _fake_fullreg)
    res = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        repo_root=str(repo),
        entry_id='gap_focus',
        entry_kind='e2e_multi',
        src_worktree_hash='s1',
        tests_worktree_hash='t1',
        db_path=str(db),
        baseline_open={'gap_focus': [[], 'OTHER']},
    ))
    assert abort_flags == [True]
    assert res.passed is False
    assert res.outcome == 'retry'
    assert 'gap_regressed' in res.reason


def test_tdd_workflow_preserves_baseline_open_across_attempts(temporal_server):
    """Attempt 1 baseline_open stays pinned on Attempt 2 even if todo is polluted."""
    seen_baselines: list[dict | None] = []
    attempt_no = {'n': 0}

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel(inp: TddSelectInput) -> TddSelectResult:
        attempt_no['n'] += 1
        if attempt_no['n'] > 2:
            return TddSelectResult(has_entry=False, outcome='exit')
        if attempt_no['n'] == 1:
            return TddSelectResult(
                has_entry=True, outcome='next', entry_id='gap_focus',
                entry_kind='e2e_multi', test_name='gap_focus', head_before='h1',
                baseline_open={'gap_focus': [[], 'OTHER']},
                baseline_open_captured=True,
            )
        # Attempt 2 sees polluted todo on disk.
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='gap_focus',
            entry_kind='e2e_multi', test_name='gap_focus', head_before='h1',
            baseline_open={
                'gap_focus': [[], 'OTHER'],
                'gap_regressed': [['i4_gfortran', 'i4_ifort', 'i8_gfortran', 'i8_ifort'], 'DIFF'],
            },
            baseline_open_captured=True,
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix(inp: TddFixInput) -> TddFixResult:
        return TddFixResult(
            outcome='next', head_before='h1',
            src_worktree_hash=f's{inp.attempt}', tests_worktree_hash='t1',
        )

    @activity.defn(name=ACT_TDD_GIT_GUARD)
    def guard(inp: TddGitGuardInput) -> TddGitGuardResult:
        return TddGitGuardResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_TARGETED_VERIFY)
    def tgt(inp: TddTargetedVerifyInput) -> TddVerifyResult:
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_FULL_REGRESSION)
    def full(inp: TddFullRegInput) -> TddVerifyResult:
        seen_baselines.append(inp.baseline_open)
        if len(seen_baselines) == 1:
            return TddVerifyResult(passed=False, outcome='retry', reason='broke gap_regressed')
        # Gate only passes once baseline check sees no regression.
        assert inp.baseline_open == {'gap_focus': [[], 'OTHER']}
        return TddVerifyResult(passed=True, outcome='next')

    @activity.defn(name=ACT_TDD_COMMIT_SRC)
    def commit(inp: TddCommitInput) -> TddCommitResult:
        return TddCommitResult(committed=True, marked_done=True)

    res = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(max_iterations=5, focus_entry_id='gap_focus'),
            [sel, fix, guard, tgt, full, commit],
            wf_id=f'test-tdd-baseline-{int(time.time() * 1000)}',
            task_queue=f'tq-tdd-baseline-{os.getpid()}',
        )
    )
    assert res.exit_code == 0
    assert seen_baselines == [
        {'gap_focus': [[], 'OTHER']},
        {'gap_focus': [[], 'OTHER']},
    ]


def test_codereview_rejects_approve_with_blocking_issues(tmp_path: Path) -> None:
    from orch.tdd_activities import _validate_codereview_report

    rep_path = tmp_path / 'gap_x_review.json'
    rep_path.write_text(json.dumps({
        'schema_version': 1,
        'id': 'gap_x',
        'verdict': 'approve',
        'blocking_issues': ['src/foo.py:1: real defect'],
        'summary': 'looks good',
    }), encoding='utf-8')
    rep, err = _validate_codereview_report(rep_path, 'gap_x')
    assert rep is None
    assert 'empty blocking_issues' in err


def test_codereview_violation_halts_non_destructively(
    tmp_path: Path, monkeypatch,
) -> None:
    from orch import tdd_activities
    from orch.tdd_types import TddCodeReviewInput

    repo = _init_tdd_repo(tmp_path / 'cr_ro')
    db = tmp_path / 'cr_ro.db'
    with Store(db) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_ro', status='open', kind='unit')])

    def _mutating_agent(*_a, **_kw):
        p = repo / 'tests' / 'parallel.f90'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('program p\nend program p\n', encoding='utf-8')
        sc = repo / 'scripts_v2' / 'touched.py'
        sc.parent.mkdir(parents=True, exist_ok=True)
        sc.write_text('x = 1\n', encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _mutating_agent)
    res = tdd_activities.u_tdd_code_review(TddCodeReviewInput(
        repo_root=str(repo),
        db_path=str(db),
        entry_id='gap_ro',
        attempt=1,
        src_worktree_hash='s1',
    ))
    assert res.approved is False
    assert res.outcome == 'agent_failed'
    assert 'halted without destructive rollback' in res.reason
    # Parallel / agent-created files MUST survive intact (no reset/checkout/unlink).
    assert (repo / 'tests' / 'parallel.f90').is_file()
    assert (repo / 'scripts_v2' / 'touched.py').is_file()
    assert list((repo / 'tdd_log').glob('codereview_violation_gap_ro_*.diff'))


def test_default_config_diagnostic_test_runs_use_no_sync() -> None:
    import re

    cfg_path = Path(__file__).resolve().parents[2] / 'configs' / 'default_config.json'
    raw = json.loads(cfg_path.read_text(encoding='utf-8'))
    for key in ('tdd', 'error_to_test', 'error_to_test_baseline'):
        for line in raw['prompt'][key]:
            if 'test.py run' in line:
                assert re.search(r'test\.py\s+run\s+--no-sync\b', line), (
                    f'{key} missing --no-sync: {line}'
                )


def test_verify_cache_invalidates_when_flow_or_config_changes(
    tmp_path: Path, monkeypatch,
) -> None:
    """H5: identical src/tests hashes must not reuse PASS across flow/config edits."""
    from orch import tdd_activities

    repo = _init_tdd_repo(tmp_path / 'h5_repo')
    cfg = repo / 'configs' / 'default_config.json'
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('{"v": 1}\n', encoding='utf-8')
    flow = repo / 'scripts_v2' / 'flow' / 'flow_cmake.cmake'
    flow.parent.mkdir(parents=True, exist_ok=True)
    flow.write_text('# v1\n', encoding='utf-8')
    db = tmp_path / 'h5.db'
    with Store(db) as s:
        s.todo.replace_all([todo_v2.Entry(id='gap_h5', status='open', kind='unit')])

    calls = 0

    def _run_unit(_tf):
        nonlocal calls
        calls += 1
        return True

    monkeypatch.setattr(verify, 'verify_unit_test_passes', _run_unit)
    inp = TddTargetedVerifyInput(
        entry_id='gap_h5', entry_kind='unit', test_name='gap_h5',
        repo_root=str(repo), db_path=str(db),
        src_worktree_hash='s1', tests_worktree_hash='t1',
    )
    r1 = tdd_activities.u_tdd_targeted_verify(inp)
    assert r1.passed and not r1.skipped and calls == 1

    # Identical inputs stay idempotent.
    r2 = tdd_activities.u_tdd_targeted_verify(inp)
    assert r2.passed and r2.skipped and calls == 1

    # Changing config or flow script must re-run verification.
    cfg.write_text('{"v": 2}\n', encoding='utf-8')
    r3 = tdd_activities.u_tdd_targeted_verify(inp)
    assert r3.passed and not r3.skipped and calls == 2

    flow.write_text('# v2\n', encoding='utf-8')
    r4 = tdd_activities.u_tdd_targeted_verify(inp)
    assert r4.passed and not r4.skipped and calls == 3

    # Full regression also rejects stale cached PASS after flow change.
    full_calls = 0

    def _fake_full(**_kw):
        nonlocal full_calls
        full_calls += 1
        with Store(db) as s:
            s.todo.replace_all([todo_v2.Entry(id='gap_h5', status='done', kind='unit')])
        return True

    monkeypatch.setattr(verify, 'run_full_regression', _fake_full)
    finp = TddFullRegInput(
        entry_id='gap_h5', entry_kind='unit',
        repo_root=str(repo), db_path=str(db),
        src_worktree_hash='s1', tests_worktree_hash='t1',
    )
    fr1 = tdd_activities.u_tdd_full_regression(finp)
    assert fr1.passed and not fr1.skipped and full_calls == 1
    fr2 = tdd_activities.u_tdd_full_regression(finp)
    assert fr2.passed and fr2.skipped and full_calls == 1
    flow.write_text('# v3\n', encoding='utf-8')
    fr3 = tdd_activities.u_tdd_full_regression(finp)
    assert fr3.passed and not fr3.skipped and full_calls == 2


def test_tdd_workflow_pauses_after_two_consecutive_empty_not_fixed(tmp_path, temporal_server):
    """Two consecutive valid not_fixed reports with files_changed=[] must pause
    cleanly instead of blind-retrying up to max_iterations, while passing the
    first reason into attempt 2's supervisor_hint."""
    seen_hints: list[str] = []

    @activity.defn(name=ACT_TDD_SELECT_ENTRY)
    def sel_nf(inp: TddSelectInput) -> TddSelectResult:
        return TddSelectResult(
            has_entry=True, outcome='next', entry_id='gap_conflict',
            entry_kind='unit', test_name='gap_conflict', head_before='abc',
        )

    @activity.defn(name=ACT_TDD_AGENT_FIX)
    def fix_nf(inp: TddFixInput) -> TddFixResult:
        seen_hints.append(inp.supervisor_hint)
        return TddFixResult(
            outcome='retry',
            conclusion='not_fixed',
            report={'conclusion': 'not_fixed', 'files_changed': [], 'root_cause': 'legacy test conflict'},
            reason='conclusion=not_fixed: legacy test conflict',
        )

    res = asyncio.run(
        _run_wf(
            temporal_server,
            TddWorkflowInput(
                repo_root='', db_path='', max_iterations=5, deterministic_max_attempts=1,
            ),
            [sel_nf, fix_nf],
            wf_id=f'test-nf-pause-{int(time.time() * 1000)}',
            task_queue=f'tq-nf-{os.getpid()}',
        )
    )
    assert res.status == WorkflowStatus.PAUSED.value
    assert res.exit_code == PAUSE_EXIT_CODE
    assert 'consecutive not_fixed for gap_conflict' in res.reason
    assert len(seen_hints) == 2
    assert 'legacy test conflict' in seen_hints[1]






