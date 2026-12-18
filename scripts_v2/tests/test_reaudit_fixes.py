"""Regression tests for fifth re-audit fixes (S01, S05-S09)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from edd import lock as lock_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import runner as runner_mod  # noqa: E402
from edd import tdd as tdd_mod  # noqa: E402
from edd import todo_v2, verify as verify_mod  # noqa: E402
from edd.store import Store  # noqa: E402
from orch import edd_activities, fix_activities, tdd_activities, unit as unit_mod, worker as worker_mod  # noqa: E402
from temporalio import activity  # noqa: E402
from orch.edd_types import (  # noqa: E402
    ACT_CONVERT_CANDIDATES,
    ACT_EDD_ENSURE_ORIGIN,
    ACT_EDD_PREFLIGHT,
    ACT_EDD_RESOLVE_PLAN,
    ACT_EDD_SUMMARY,
    ACT_F2C_CHECK_FATAL,
    ACT_F2C_SCAN_PENDING,
    ACT_STEM_APPLY_PASS,
    ACT_STEM_BENCH_CLASSIFY,
    ACT_STEM_BUILD,
    ACT_STEM_SELECT_SETUP,
    ConvertCandidatesResult,
    EddEnsureOriginResult,
    EddLoadStateResult,
    EddPreflightResult,
    EddResolvePlanResult,
    EddSummaryInput,
    EddSummaryResult,
    EddWorkflowInput,
    F2cCheckFatalInput,
    F2cCheckFatalResult,
    F2cScanPendingResult,
    StemApplyPassInput,
    StemBenchClassifyResult,
    StemBuildResult,
    StemSelectSetupResult,
)
from orch.edd_workflow import EddWorkflow  # noqa: E402
from orch.fix_activities import u_et_verify_fails  # noqa: E402
from orch.fix_types import EtVerifyFailsInput  # noqa: E402
from orch.tdd_types import TddCommitInput, TddGitGuardInput, TddRepairInput  # noqa: E402
from util import agent_runner as agent_runner_mod  # noqa: E402
from temporalio.testing import WorkflowEnvironment  # noqa: E402
from temporalio.worker import Worker  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(lock_mod, '_lock_path', lambda: tmp_path / '.test_build.lock')


def test_s01_worker_reconcile_queries_all_queues_and_verifies_pgid_start(
    tmp_path: Path, monkeypatch,
) -> None:
    seen_tq: list[object] = []

    async def _fake_list_running(_client, *, task_queue=None):
        seen_tq.append(task_queue)
        return ['other-queue-wf']

    seen_active: list[tuple[str, ...]] = []

    def _fake_reconcile(root, db_path, *, active_workflow_ids=()):
        seen_active.append(tuple(active_workflow_ids))
        return {}

    monkeypatch.setattr(worker_mod, 'list_running_workflows', _fake_list_running)
    monkeypatch.setattr(worker_mod, 'reconcile_crash', _fake_reconcile)
    monkeypatch.setattr(worker_mod, 'default_workflows', lambda: [EddWorkflow])
    monkeypatch.setattr(worker_mod, 'default_activities', lambda: [])

    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path):
        pass

    async def _run() -> None:
        class _FakeWorker:
            def __init__(self, *_a, **_kw):
                pass

            async def run(self) -> None:
                return None

        monkeypatch.setattr(worker_mod, 'Worker', _FakeWorker)
        async with await WorkflowEnvironment.start_time_skipping() as env:
            w = await worker_mod.run_worker(
                client=env.client,
                install_signals=False,
                reconcile_on_start=True,
                repo_root=tmp_path,
                db_path=db_path,
            )
            assert w is not None

    asyncio.run(_run())
    assert seen_tq == [None]
    assert seen_active == [('other-queue-wf',)]

    # PID reuse guard rejects a process started much later than agent_started.
    monkeypatch.setattr(unit_mod, '_proc_start_epoch', lambda _pid: 2_000_000_000.0)
    assert unit_mod._pgid_matches_unit_start(12345, '2026-12-18 10:00:00', '2026-12-18 10:00:01') is False


def test_s05_dry_run_stem_mode_never_writes_pass_or_milestones(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.corpus.ensure('demo', target_dir=str(tmp_path / 'demo'))
        s.stems.set_status('demo', 'a.f90', 'TODO')

    apply_called: list[str] = []
    # Direct activity checks: dry_run skips writes even if called.
    res_pass = edd_activities.u_stem_apply_pass(StemApplyPassInput(
        db_path=str(db_path), corpus='demo', key='a.f90', stem='a', dry_run=True,
    ))
    assert res_pass.ok is True and res_pass.reason == 'dry_run'

    ctx_fake = SimpleNamespace(
        cpp_candidates=tmp_path / 'cand',
        stem_status={'a.f90': 'PASS'},
    )
    monkeypatch.setattr(edd_activities, '_build_ctx', lambda **_kw: (ctx_fake, tmp_path, db_path, 'demo'))
    monkeypatch.setattr(edd_activities, '_load_stems_from_store_or_file', lambda *_a: {'a.f90': 'PASS'})
    edd_activities.u_f2c_check_fatal(F2cCheckFatalInput(db_path=str(db_path), corpus='demo', dry_run=True))
    monkeypatch.setattr(edd_activities.edd_mods, 'edd_summary', lambda _ctx: None)
    edd_activities.u_edd_summary(EddSummaryInput(db_path=str(db_path), corpus='demo', dry_run=True))

    with Store(db_path) as s:
        assert s.stems.get('demo', 'a.f90')['status'] == 'TODO'
        assert s.events.query(workflow_id=None) == []

    # Full workflow execution under dry_run=True and keep_going=True stops cleanly without ACT_STEM_APPLY_PASS.
    @activity.defn(name='u_reconcile_crash')
    def _reconcile(_i: dict) -> dict:
        return {}

    @activity.defn(name='u_wf_lifecycle')
    def _lifecycle(_i: dict) -> dict:
        return {}

    @activity.defn(name='u_edd_load_state')
    def _load_state(_i: dict) -> EddLoadStateResult:
        return EddLoadStateResult(ok=True, is_baseline=False)

    @activity.defn(name=ACT_EDD_PREFLIGHT)
    def _preflight(_i) -> EddPreflightResult:
        return EddPreflightResult(ok=True, corpus='demo')

    @activity.defn(name=ACT_EDD_ENSURE_ORIGIN)
    def _origin(_i) -> EddEnsureOriginResult:
        return EddEnsureOriginResult(ok=True)

    @activity.defn(name=ACT_EDD_RESOLVE_PLAN)
    def _plan(_i) -> EddResolvePlanResult:
        return EddResolvePlanResult(ok=True, n_sources=1)

    @activity.defn(name=ACT_CONVERT_CANDIDATES)
    def _convert(_i) -> ConvertCandidatesResult:
        return ConvertCandidatesResult(ok=True, converted=True)

    @activity.defn(name=ACT_F2C_SCAN_PENDING)
    def _scan(_i) -> F2cScanPendingResult:
        return F2cScanPendingResult(enabled=True, pending=[])

    @activity.defn(name=ACT_F2C_CHECK_FATAL)
    def _fatal(inp: F2cCheckFatalInput) -> F2cCheckFatalResult:
        assert inp.dry_run is True
        return F2cCheckFatalResult(ok=True)

    @activity.defn(name=ACT_STEM_SELECT_SETUP)
    def _select(_i) -> StemSelectSetupResult:
        return StemSelectSetupResult(has_stem=True, key='a.f90', stem='a')

    @activity.defn(name=ACT_STEM_BUILD)
    def _build(_i) -> StemBuildResult:
        return StemBuildResult(build_ok=True)

    @activity.defn(name=ACT_STEM_BENCH_CLASSIFY)
    def _bench(_i) -> StemBenchClassifyResult:
        return StemBenchClassifyResult(stem_result='PASS')

    @activity.defn(name=ACT_STEM_APPLY_PASS)
    def _apply(_i) -> edd_activities.StemApplyPassResult:
        apply_called.append('called')
        return edd_activities.StemApplyPassResult(ok=True)

    @activity.defn(name=ACT_EDD_SUMMARY)
    def _summary(inp: EddSummaryInput) -> EddSummaryResult:
        assert inp.dry_run is True
        return EddSummaryResult(n_pass=0, n_fail=0, total=1)

    async def _run_wf() -> None:
        async with await WorkflowEnvironment.start_time_skipping() as env:
            with ThreadPoolExecutor(max_workers=4) as pool:
                async with Worker(
                    env.client,
                    task_queue='q-s05',
                    workflows=[EddWorkflow],
                    activities=[
                        _reconcile, _lifecycle, _load_state,
                        _preflight, _origin, _plan, _convert, _scan, _fatal,
                        _select, _build, _bench, _apply, _summary,
                    ],
                    activity_executor=pool,
                ):
                    res = await env.client.execute_workflow(
                        EddWorkflow.run,
                        EddWorkflowInput(
                            corpus='demo',
                            repo_root=str(tmp_path),
                            db_path=str(db_path),
                            dry_run=True,
                            keep_going=True,
                            runtime_mode='stem',
                        ),
                        id='wf-s05-dry',
                        task_queue='q-s05',
                    )
                    assert res.status == 'COMPLETED'
                    assert 'dry_run' in res.reason

    asyncio.run(_run_wf())
    assert apply_called == []


def test_s06_expected_build_configs_ignores_missing_ifort_on_path(monkeypatch) -> None:
    monkeypatch.setattr(runner_mod, 'intel_env', lambda: {'PATH': '/only-gfortran'})
    assert verify_mod.expected_build_configs() == {
        'i4_gfortran', 'i8_gfortran', 'i4_ifort', 'i8_ifort',
    }


def test_s07_repro_rejects_fixture_error_not_found_and_wrong_fortran_cfg(
    tmp_path: Path, monkeypatch,
) -> None:
    # 1) Pytest fixture error (exits 1 with '1 error' and no 'failed') -> rejected.
    err_test = tmp_path / 'test_fixture_err.py'
    err_test.write_text(
        'import pytest\n'
        '@pytest.fixture\n'
        'def bad():\n'
        '    raise RuntimeError("boom")\n'
        'def test_gap(bad):\n'
        '    assert True\n',
        encoding='utf-8',
    )
    assert verify_mod.verify_unit_test_fails(err_test) is False

    # 2) NOT_FOUND status -> never counts as alforce failure.
    monkeypatch.setattr(verify_mod, '_run_all', lambda *_a, **_k: [
        runner_mod.RunResult('gap_x', 'gfortran', False, runner_mod.NOT_FOUND),
    ])
    assert verify_mod.verify_test_fails('gap_x') is False

    # 3) Mismatched Fortran baseline config: alforce failed only on i8/ifort, Fortran built only i4/gfortran.
    monkeypatch.setattr(verify_mod, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner_mod, 'CACHE_DIR', tmp_path / 'cache')
    (tmp_path / 'cache').mkdir()
    bd_g = tmp_path / 'build_test_v2_i4_gfortran' / 'gen' / 'gap_cfg'
    bd_g.mkdir(parents=True)
    (bd_g / 'f2c_gap_cfg_gfortran').write_text('exe', encoding='utf-8')
    monkeypatch.setattr(verify_mod, '_run_all', lambda *_a, **_k: [
        runner_mod.RunResult('gap_cfg', 'ifort', True, runner_mod.CPP_BUILD_FAIL),
        runner_mod.RunResult('gap_cfg', 'gfortran', False, runner_mod.PASS),
    ])
    res = u_et_verify_fails(EtVerifyFailsInput(
        repo_root=str(tmp_path),
        db_path=str(tmp_path / '.alforce' / 'state.db'),
        corpus='demo',
        key='a.f90',
        et_tests={'e2e_single': {'gap_cfg': 'tests/e2e_single/gap_cfg.f90'}},
        verify_attempt=1,
    ))
    assert res.ok is False
    assert 'Fortran binary not found' in res.reason


def test_s08_commit_src_cache_checks_hash_entry_open_verify_only_and_undeclared(
    tmp_path: Path,
) -> None:
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.email', 't@example.com'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'config', 'user.name', 'Test'], check=True)
    fa = tmp_path / 'src' / 'a.py'
    fb = tmp_path / 'src' / 'b.py'
    fa.parent.mkdir(parents=True, exist_ok=True)
    fa.write_text('v0\n', encoding='utf-8')
    fb.write_text('b0\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(tmp_path), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(tmp_path), 'commit', '-qm', 'base'], check=True)

    # 1) Reopened entry with attempt=1 must not skip via stale unit completion row.
    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_s08', status='open', kind='e2e_single', fail_type='DIFF'),
        ])
        uk = 'tdd:commit:gap_s08:1'
        ex = s.units.start(uk, kind='tdd_commit_src')
        s.units.finish(uk, exec_id=ex, status='completed', result={'marked_done': True, 'committed': True})
    fa.write_text('v1\n', encoding='utf-8')
    res_reopen = tdd_activities.u_tdd_commit_src(TddCommitInput(
        repo_root=str(tmp_path),
        entry_id='gap_s08',
        attempt=1,
        report={'files_changed': ['src/a.py']},
        db_path=str(db_path),
        src_worktree_hash='wrong_hash',
    ))
    assert res_reopen.committed is False and res_reopen.marked_done is False

    # 2) verify_only rejects dirty src/ worktree.
    res_vo = tdd_activities.u_tdd_commit_src(TddCommitInput(
        repo_root=str(tmp_path),
        entry_id='gap_s08',
        attempt=2,
        verify_only=True,
        db_path=str(db_path),
    ))
    assert res_vo.committed is False
    assert 'verify_only requires clean src/' in res_vo.reason

    # 3) Undeclared dirty src/ file causes commit_src_with_output to reject.
    fb.write_text('b1\n', encoding='utf-8')
    committed, err = tdd_mod.commit_src_with_output(
        tmp_path,
        todo_v2.Entry(id='gap_s08', status='open', kind='e2e_single', fail_type='DIFF'),
        'Tester/agent',
        files_changed=['src/a.py'],
    )
    assert committed is False
    assert 'undeclared dirty src/' in err


def test_s09_early_stop_keeps_target_open_and_no_sync_leaves_db_untouched(
    tmp_path: Path, monkeypatch,
) -> None:
    import test as test_cli

    db_path = tmp_path / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_target', status='open', kind='e2e_single', fail_type='DIFF', configs=['i4_gfortran']),
            todo_v2.Entry(id='gap_other', status='done', kind='e2e_single', fail_type='OTHER', configs=[]),
        ])

    monkeypatch.setattr(verify_mod, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_target', 'gap_other'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda _t: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'load_blacklist', lambda: {})
    monkeypatch.setattr(verify_mod, '_run_all', lambda *_a, **kw: (
        kw['stop_after_config']([runner_mod.RunResult('gap_target', 'gfortran', False, runner_mod.PASS)])
        and [
            runner_mod.RunResult('gap_target', 'gfortran', False, runner_mod.PASS),
            runner_mod.RunResult('gap_other', 'gfortran', False, runner_mod.DIFF),
        ]
    ))

    ok = verify_mod.run_full_regression(
        todo_path=db_path,
        stop_after_config=lambda _r: True,
        keep_open_ids={'gap_target'},
    )
    assert ok is False
    with Store(db_path) as s:
        assert s.todo.get('gap_target').status == 'open'

    # --no-sync skips save_results and sync_todo_v2_incremental.
    monkeypatch.setattr(test_cli, 'TODO_PATH', db_path)
    monkeypatch.setattr(test_cli, '_apply_test_dir', lambda _a: 0)
    monkeypatch.setattr(runner_mod, 'discover_tests', lambda: ['gap_target'])
    monkeypatch.setattr(runner_mod, 'classify_test', lambda _t: 'e2e_single')
    monkeypatch.setattr(runner_mod, 'run_all', lambda *_a, **_k: [
        runner_mod.RunResult('gap_target', 'gfortran', False, runner_mod.PASS),
    ])
    sync_calls: list[str] = []
    monkeypatch.setattr(verify_mod, 'sync_todo_v2_incremental', lambda *a, **k: sync_calls.append('sync'))
    monkeypatch.setattr(runner_mod, 'save_results', lambda *a, **k: sync_calls.append('save'))

    class Args:
        dir = None
        affected = False
        suite = None
        names = ['gap_target']
        filter = ''
        kind = None
        fc = 'gfortran'
        i = 4
        cc = 'g++'
        mode = 'release'
        verbose = False
        no_sync = True

    assert test_cli._cmd_run_locked(Args()) == 0
    assert sync_calls == []


def test_h01_multifile_cleanup_and_repair_preserve_preexisting_files(
    tmp_path: Path, monkeypatch,
) -> None:
    repo = tmp_path / 'h01_repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 't@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
    tracked = repo / 'tests' / 'e2e_single' / 'existing.f'
    tracked.parent.mkdir(parents=True)
    tracked.write_text('      program existing\n      end\n', encoding='utf-8')
    (repo / '.github' / 'skills' / 'repair-test-case').mkdir(parents=True)
    (repo / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md').write_text('repair skill\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)

    # Pre-existing untracked sibling file inside multi-file dir gap_x must survive new.f cleanup.
    multi_dir = repo / 'tests' / 'e2e_multi' / 'gap_x'
    multi_dir.mkdir(parents=True)
    old_f = multi_dir / 'old.f'
    new_f = multi_dir / 'new.f'
    old_f.write_text('preexisting sibling\n', encoding='utf-8')
    new_f.write_text('new bad test\n', encoding='utf-8')
    fix_activities._cleanup_et_tests(
        repo,
        {'e2e_multi': {'gap_x': 'tests/e2e_multi/gap_x'}},
        preexisting_untracked={'tests/e2e_multi/gap_x/old.f'},
    )
    assert old_f.exists()
    assert not new_f.exists()

    # Pre-existing tracked edit in tests/ must survive u_tdd_repair_test rollback & check_git_guard.
    tracked.write_text('      program modified_by_other\n      end\n', encoding='utf-8')
    (repo / 'src').mkdir(exist_ok=True)
    (repo / 'src' / 'a.py').write_text('dirty src\n', encoding='utf-8')
    db_path = repo / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_h01', status='open', kind='e2e_single', fail_type='DIFF'),
        ])
    monkeypatch.setattr(tdd_activities.agent_mod, 'run', lambda *a, **k: 0)
    tdd_activities.u_tdd_repair_test(TddRepairInput(
        repo_root=str(repo),
        entry_id='gap_h01',
        attempt=1,
        preexisting_dirty_tests=['tests/e2e_single/existing.f'],
        db_path=str(db_path),
    ))
    assert 'modified_by_other' in tracked.read_text(encoding='utf-8')

    guard_res = tdd_activities.u_tdd_git_guard(TddGitGuardInput(
        repo_root=str(repo),
        entry_id='gap_h01',
        attempt=1,
        head_before=subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip(),
        src_worktree_hash='h',
        preexisting_dirty_tests=['tests/e2e_single/existing.f'],
        db_path=str(db_path),
    ))
    assert guard_res.passed is True


def test_h02_repair_defers_src_commit_when_repair_fails_or_before_gates(
    tmp_path: Path, monkeypatch,
) -> None:
    repo = tmp_path / 'h02_repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 't@example.com'], check=True)
    subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
    src_f = repo / 'src' / 'a.py'
    src_f.parent.mkdir(parents=True)
    src_f.write_text('v0\n', encoding='utf-8')
    (repo / '.github' / 'skills' / 'repair-test-case').mkdir(parents=True)
    (repo / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md').write_text('repair skill\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(repo), 'add', '.'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'base'], check=True)
    head0 = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()

    db_path = repo / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_h02', status='open', kind='e2e_single', fail_type='DIFF'),
        ])
    src_f.write_text('v1\n', encoding='utf-8')
    monkeypatch.setattr(tdd_activities.agent_mod, 'run', lambda *a, **k: 1)
    rep_res = tdd_activities.u_tdd_repair_test(TddRepairInput(
        repo_root=str(repo),
        entry_id='gap_h02',
        attempt=1,
        need_help_src_fixed=True,
        report={'files_changed': ['src/a.py'], 'root_cause': 'rc'},
        db_path=str(db_path),
    ))
    assert rep_res.outcome == 'agent_failed'
    assert rep_res.src_committed is False
    head1 = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    assert head1 == head0


def test_h05_no_test_prefix_alias_in_report_cleanup_and_validation(tmp_path: Path) -> None:
    rdir = tmp_path / 'tdd_log'
    rdir.mkdir()
    sibling = rdir / 'gap_x_report.json'
    sibling.write_text(json.dumps({
        'schema_version': 1, 'id': 'gap_x', 'conclusion': 'fixed',
        'root_cause': 'rc', 'files_changed': ['src/a.py'],
        'verification': [{'command': 'c', 'result': 'pass'}],
    }), encoding='utf-8')
    assert report_mod.report_path(tmp_path, 'test_gap_x') == rdir / 'test_gap_x_report.json'
    report_mod.remove_report(tmp_path, 'test_gap_x')
    assert sibling.exists()
    errs = report_mod.validate_report(json.loads(sibling.read_text(encoding='utf-8')), 'test_gap_x')
    assert any('does not match' in e for e in errs)


def test_h06_repo_root_agent_config_and_malformed_prompt_cfg_fail_fast(tmp_path: Path) -> None:
    ws = tmp_path / 'ws'
    ws.mkdir()
    (ws / 'config.json').write_text(json.dumps({
        'agent': [{'name': 'ws-agent', 'args': ['echo', '{prompt}']}],
    }), encoding='utf-8')
    prof = agent_runner_mod.load_agent_config('ws-agent', repo_root=ws)
    assert prof['name'] == 'ws-agent'

    bad_ws = tmp_path / 'bad_ws'
    bad_ws.mkdir()
    (bad_ws / 'config.json').write_text('{bad json', encoding='utf-8')
    with pytest.raises(RuntimeError, match='Failed to load config'):
        fix_activities._build_et_prompt(
            bad_ws, stem='a', subdir='b', fail_summary='s', src_file='f',
            build_log='l', baseline=False, verify_attempt=1,
        )


def test_convert_project_configs_dir_resolves_against_repo_root(tmp_path: Path, monkeypatch) -> None:
    import importlib.util

    cp_path = Path(__file__).resolve().parents[2] / '.github' / 'skills' / 'convert' / 'scripts' / 'convert_project.py'
    spec = importlib.util.spec_from_file_location('convert_project_reaudit', cp_path)
    assert spec and spec.loader
    cp_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cp_mod)

    repo = tmp_path / 'repo'
    (repo / 'configs').mkdir(parents=True)
    (repo / 'benchmark' / '012-DEMO').mkdir(parents=True)
    proto = repo / 'benchmark' / '012-DEMO' / 'protocol.json'
    proto.write_text(json.dumps({'version': 1, 'units': []}), encoding='utf-8')
    cfg_file = repo / 'configs' / 'f2c_demo.json'
    cfg_file.write_text(json.dumps({
        'name': 'demo',
        'protocol': 'benchmark/012-DEMO/protocol.json',
        'target_dir': 'build_demo',
        'include_dirs': ['benchmark/012-DEMO/inc'],
    }), encoding='utf-8')

    seen: list[tuple[str, Path]] = []
    from scripts_v2 import build_plan as bp_mod
    monkeypatch.setattr(bp_mod, 'resolve', lambda c, pdir: (seen.append((c['protocol'], pdir)) or c))

    cfg, pdir = cp_mod.load_project_config(cfg_file)
    assert pdir == repo.resolve()
    assert cfg['protocol'] == str(proto.resolve())
    assert cfg['include_dirs'] == [str((repo / 'benchmark' / '012-DEMO' / 'inc').resolve())]
    assert seen == [(str(proto.resolve()), repo.resolve())]


