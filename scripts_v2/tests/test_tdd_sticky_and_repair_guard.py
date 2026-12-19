"""Unit tests for TDD sticky retrying entry and repair-test-case scope guard."""

from __future__ import annotations

import asyncio
import subprocess
import types
from pathlib import Path

from scripts_v2.edd import todo_v2
from scripts_v2.edd.store import Store
from scripts_v2.orch import tdd_activities, tdd_workflow as tdd_wf_mod
from scripts_v2.orch.tdd_types import (
    ACT_TDD_AGENT_FIX,
    ACT_TDD_COMMIT_SRC,
    ACT_TDD_FULL_REGRESSION,
    ACT_TDD_GIT_GUARD,
    ACT_TDD_SELECT_ENTRY,
    ACT_TDD_TARGETED_VERIFY,
    TddCommitResult,
    TddFixResult,
    TddFullRegInput,
    TddGitGuardResult,
    TddRepairInput,
    TddSelectInput,
    TddSelectResult,
    TddVerifyResult,
    TddWorkflowInput,
)


def _git(repo: Path, *args: str) -> str:
    res = subprocess.run(
        ['git', '-C', str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout.strip()


def _init_repo(repo: Path) -> None:
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Test')
    for rel, content in (
        ('src/a.py', 'x = 1\n'),
        ('scripts_v2/flow/run.py', 'v = 1\n'),
        ('tests/blacklist.json', '{"common": []}\n'),
        ('tests/e2e_single/gap_demo.f', '      program p\n      end\n'),
        ('.github/skills/repair-test-case/SKILL.md', '# repair\n'),
    ):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'base')


def test_tdd_workflow_sticks_to_retrying_entry_and_clears_on_done(monkeypatch) -> None:
    seen_prefer: list[str] = []
    full_calls = 0

    async def fake_run_act(self, name, arg, *_rest, **_kw):
        nonlocal full_calls
        if name == ACT_TDD_SELECT_ENTRY:
            seen_prefer.append(arg.prefer_entry_id)
            if len(seen_prefer) == 1:
                return TddSelectResult(has_entry=True, outcome='next', entry_id='gap_z')
            if len(seen_prefer) == 2:
                return TddSelectResult(has_entry=True, outcome='next', entry_id=arg.prefer_entry_id)
            return TddSelectResult(has_entry=False, outcome='exit', reason='done')
        if name == ACT_TDD_AGENT_FIX:
            return TddFixResult(outcome='next', conclusion='fixed', src_worktree_hash='h1')
        if name == ACT_TDD_GIT_GUARD:
            return TddGitGuardResult(passed=True, outcome='next')
        if name == ACT_TDD_TARGETED_VERIFY:
            return TddVerifyResult(passed=True, outcome='next')
        if name == ACT_TDD_FULL_REGRESSION:
            full_calls += 1
            if full_calls == 1:
                return TddVerifyResult(passed=False, outcome='retry', reason='broke other')
            return TddVerifyResult(passed=True, outcome='next')
        if name == ACT_TDD_COMMIT_SRC:
            return TddCommitResult(committed=True, marked_done=True, git_commit='deadbeef')
        return {}

    monkeypatch.setattr(tdd_wf_mod.workflow, 'info', lambda: types.SimpleNamespace(
        workflow_id='wf1', run_id='run1', parent=object(),
    ))
    monkeypatch.setattr(tdd_wf_mod.TddWorkflow, '_run_act', fake_run_act)

    wf = tdd_wf_mod.TddWorkflow()
    res = asyncio.run(wf._run_inner(TddWorkflowInput(max_iterations=5)))

    assert res.exit_code == 0
    assert seen_prefer == ['', 'gap_z', '']


def test_u_tdd_select_entry_prefers_retrying_entry_over_earlier_open(tmp_path: Path) -> None:
    repo = tmp_path / 'repo'
    (repo / 'tests' / 'e2e_single').mkdir(parents=True)
    for name in ('gap_arpack', 'gap_typebound'):
        (repo / 'tests' / 'e2e_single' / f'{name}.f').write_text(
            f'      program {name}\n      end\n', encoding='utf-8',
        )
    db_path = repo / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_arpack', status='open', kind='e2e_single', fail_type='OTHER'),
            todo_v2.Entry(id='gap_typebound', status='open', kind='e2e_single', fail_type='OTHER'),
        ])

    r_default = tdd_activities.u_tdd_select_entry(TddSelectInput(
        repo_root=str(repo), db_path=str(db_path), iteration=1, run_key='rk1',
    ))
    assert r_default.entry_id == 'gap_arpack'

    r_sticky = tdd_activities.u_tdd_select_entry(TddSelectInput(
        repo_root=str(repo), db_path=str(db_path), iteration=2, run_key='rk1',
        prefer_entry_id='gap_typebound',
    ))
    assert r_sticky.entry_id == 'gap_typebound'

    with Store(db_path) as s:
        s.todo.mark_done('gap_typebound')
    r_fallback = tdd_activities.u_tdd_select_entry(TddSelectInput(
        repo_root=str(repo), db_path=str(db_path), iteration=3, run_key='rk1',
        prefer_entry_id='gap_typebound',
    ))
    assert r_fallback.entry_id == 'gap_arpack'


def test_u_tdd_repair_test_rejects_out_of_scope_edits_and_commits(
    tmp_path: Path, monkeypatch,
) -> None:
    repo = tmp_path / 'repo'
    _init_repo(repo)
    db_path = repo / '.alforce' / 'state.db'

    def _run_repair(mutator, attempt: int):
        with Store(db_path) as s:
            s.todo.replace_all([
                todo_v2.Entry(id='gap_demo', status='open', kind='e2e_single', fail_type='DIFF'),
            ])
        def _fake_agent(*_a, **_k) -> int:
            ret = mutator()
            return ret if isinstance(ret, int) and ret == 0 else 0

        monkeypatch.setattr(tdd_activities.agent_mod, 'run', _fake_agent)
        return tdd_activities.u_tdd_repair_test(TddRepairInput(
            repo_root=str(repo), entry_id='gap_demo', attempt=attempt, db_path=str(db_path),
        ))

    res_src = _run_repair(lambda: (repo / 'src' / 'a.py').write_text('x = 2\n', encoding='utf-8'), 1)
    assert res_src.outcome == 'retry'
    assert 'src/' in res_src.reason
    _git(repo, 'checkout', '--', 'src/a.py')

    res_scripts = _run_repair(
        lambda: (repo / 'scripts_v2' / 'flow' / 'run.py').write_text('v = 2\n', encoding='utf-8'),
        2,
    )
    assert res_scripts.outcome == 'retry'
    assert 'scripts_v2/' in res_scripts.reason
    _git(repo, 'checkout', '--', 'scripts_v2/flow/run.py')

    res_bl = _run_repair(
        lambda: (repo / 'tests' / 'blacklist.json').write_text('{"common": ["gap_demo"]}\n', encoding='utf-8'),
        3,
    )
    assert res_bl.outcome == 'retry'
    assert 'tests/blacklist.json' in res_bl.reason
    _git(repo, 'checkout', '--', 'tests/blacklist.json')

    def _commit_scripts() -> int:
        (repo / 'scripts_v2' / 'flow' / 'run.py').write_text('v = 3\n', encoding='utf-8')
        _git(repo, 'add', 'scripts_v2/flow/run.py')
        _git(repo, 'commit', '-qm', 'out of scope commit')
        return 0

    res_commit = _run_repair(_commit_scripts, 4)
    assert res_commit.outcome == 'retry'
    assert 'scripts_v2/flow/run.py' in res_commit.reason
    _git(repo, 'reset', '--hard', 'HEAD~1')

    res_ok = _run_repair(
        lambda: (repo / 'tests' / 'e2e_single' / 'gap_demo.f').write_text(
            '      program p_fixed\n      end\n', encoding='utf-8',
        ),
        5,
    )
    assert res_ok.outcome == 'retry'
    assert res_ok.reason == ''


def test_u_tdd_fullreg_rejects_fix_skips_ignored_open(tmp_path: Path, monkeypatch) -> None:
    from contextlib import contextmanager

    repo = tmp_path / 'repo'
    _init_repo(repo)
    db_path = repo / '.alforce' / 'state.db'
    with Store(db_path) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_focus', status='open', kind='e2e_single', fail_type='OTHER'),
            todo_v2.Entry(id='gap_sibling', status='open', kind='e2e_single', fail_type='OTHER'),
        ])

    abort_flags: list[bool] = []

    @contextmanager
    def _fake_capture_stats():
        yield {'n_total': 2, 'n_pass': 1, 'n_fail': 1, 'n_skip': 0, 'n_cases': 2}

    def _fake_run_full_regression(*, stop_after_config=None, keep_open_ids=None, passed_ids=None, **_kw):
        assert stop_after_config is not None
        assert keep_open_ids == {'gap_focus'}
        cfg_results = [
            types.SimpleNamespace(test='gap_focus', status='PASS', config='i4_ifort'),
            types.SimpleNamespace(test='gap_sibling', status='CPP_BUILD_FAIL', config='i4_ifort'),
        ]
        abort = bool(stop_after_config(cfg_results))
        abort_flags.append(abort)
        if not abort and passed_ids is not None:
            passed_ids.add('gap_focus')
        return not abort

    monkeypatch.setattr(tdd_activities.verify, 'capture_stats', _fake_capture_stats)
    monkeypatch.setattr(tdd_activities.verify, 'run_full_regression', _fake_run_full_regression)

    res = tdd_activities.u_tdd_full_regression(TddFullRegInput(
        repo_root=str(repo),
        entry_id='gap_focus',
        entry_kind='e2e_single',
        src_worktree_hash='s1',
        tests_worktree_hash='t1',
        db_path=str(db_path),
        ignored_open_ids=['gap_sibling'],
    ))

    assert abort_flags == [False]
    assert res.passed is True
    assert res.outcome == 'next'
