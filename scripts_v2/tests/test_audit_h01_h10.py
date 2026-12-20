"""Regression tests for harness static audit findings H01, H02, H05, H06."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import agent as agent_mod  # noqa: E402
from edd import report as report_mod  # noqa: E402
from edd import todo_v2  # noqa: E402
from edd.store import Store  # noqa: E402
from git_utils import git, git_head  # noqa: E402
from orch import fix_activities as fix_acts  # noqa: E402
from orch import tdd_activities as tdd_acts  # noqa: E402
from orch.fix_types import EtAgentInput, EtVerifyStructureInput  # noqa: E402
from orch.tdd_types import TddFixInput, TddRepairInput  # noqa: E402
from test_fix_workflow import _init_fix_repo  # noqa: E402


def test_h01_et_structure_preserves_preexisting_dirty_src_and_untracked_tests(
    tmp_path: Path, monkeypatch,
) -> None:
    repo, cfg = _init_fix_repo(tmp_path / 'h01_repo')
    db = repo / '.alforce' / 'state.db'
    head0 = git_head(repo)

    # Pre-existing files created before u_et_agent starts.
    pre_test = repo / 'tests' / 'e2e_single' / 'other_untracked.f'
    pre_test.write_text('      PROGRAM OTHER\n      END\n', encoding='utf-8')
    pre_src = repo / 'src' / 'passes' / 'a.py'
    pre_src.write_text('x = 99\n', encoding='utf-8')
    new_src = repo / 'src' / 'passes' / 'unauthorized.py'

    def _fake_agent_run(*_a, **_kw):
        # Agent violates scope by adding an unauthorized src/ file and an invalid test.
        new_src.write_text('bad = 1\n', encoding='utf-8')
        bad_test = repo / 'tests' / 'e2e_single' / 'not_a_gap.f'
        bad_test.write_text('      PROGRAM BAD\n      END\n', encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _fake_agent_run)
    agent_res = fix_acts.u_et_agent(EtAgentInput(
        config_path=str(cfg),
        repo_root=str(repo),
        db_path=str(db),
        corpus='demo',
        key='mis/foo.f',
        stem='foo.f',
        fail_summary='DIFF',
        src_file='mis/foo.f',
        head_before=head0,
        fix_round=1,
        verify_attempt=1,
    ))
    assert 'tests/e2e_single/other_untracked.f' in agent_res.preexisting_untracked_tests
    assert 'src/passes/a.py' in agent_res.preexisting_dirty_src

    res = fix_acts.u_et_verify_structure(EtVerifyStructureInput(
        config_path=str(cfg),
        repo_root=str(repo),
        db_path=str(db),
        corpus='demo',
        key='mis/foo.f',
        stem='foo.f',
        head_before=agent_res.head_before,
        preexisting_untracked_tests=agent_res.preexisting_untracked_tests,
        preexisting_dirty_src=agent_res.preexisting_dirty_src,
        preexisting_dirty_tests=agent_res.preexisting_dirty_tests,
        fix_round=1,
        verify_attempt=1,
    ))
    assert res.ok is False
    # Agent's unauthorized files were cleaned, pre-existing work survived untouched.
    assert not new_src.exists()
    assert not (repo / 'tests' / 'e2e_single' / 'not_a_gap.f').exists()
    assert pre_test.exists()
    assert pre_src.read_text(encoding='utf-8') == 'x = 99\n'


def test_h02_empty_need_help_never_commits_unrelated_src_and_keeps_report_for_repair(
    tmp_path: Path, monkeypatch,
) -> None:
    repo, _cfg = _init_fix_repo(tmp_path / 'h02_repo')
    db = repo / '.alforce' / 'state.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_nh', status='open', kind='e2e_single',
                          fail_type='BUILD_FAIL', configs=['i4_gfortran']),
        ])

    skill_file = repo / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md'
    skill_file.parent.mkdir(parents=True, exist_ok=True)
    skill_file.write_text('# repair-test-case\nRepair only test infra.\n', encoding='utf-8')
    git(repo, 'add', '.github/skills/repair-test-case/SKILL.md')
    git(repo, 'commit', '-qm', 'add skill')

    # Simulate an unrelated dirty file already sitting in src/.
    (repo / 'src' / 'passes' / 'a.py').write_text('x = 42\n', encoding='utf-8')

    def _fixer_need_help(*_a, **_kw):
        rp = report_mod.report_path(repo, 'gap_nh')
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps({
            'schema_version': 1,
            'id': 'gap_nh',
            'conclusion': 'need_help',
            'root_cause': 'CMake missing include dir',
            'files_changed': [],
            'verification': [{'command': 'python3 scripts_v2/test.py run gap_nh', 'result': 'fail'}],
        }), encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _fixer_need_help)
    fix_res = tdd_acts.u_tdd_agent_fix(TddFixInput(
        entry_id='gap_nh',
        repo_root=str(repo),
        db_path=str(db),
        attempt=1,
    ))
    assert fix_res.outcome == 'need_help'
    assert fix_res.need_help_src_fixed is False

    # Even if a repair call happens with declared src/, the report must remain on disk while
    # the repair agent executes, and only be removed after repair completes.
    (repo / 'src' / 'passes' / 'a.py').write_text('x = 77\n', encoding='utf-8')
    declared_rep = {
        'schema_version': 1,
        'id': 'gap_nh',
        'conclusion': 'need_help',
        'root_cause': 'partial src fix plus broken test',
        'files_changed': ['src/passes/a.py'],
        'verification': [{'command': 'pytest x', 'result': 'pass'}],
    }
    report_seen_during_repair: list[bool] = []
    prompt_seen: list[str] = []

    def _repair_agent(prompt, *_a, **_kw):
        prompt_seen.append(prompt)
        report_seen_during_repair.append(report_mod.report_path(repo, 'gap_nh').exists())
        return 0

    monkeypatch.setattr(agent_mod, 'run', _repair_agent)
    rep_res = tdd_acts.u_tdd_repair_test(TddRepairInput(
        entry_id='gap_nh',
        repo_root=str(repo),
        db_path=str(db),
        attempt=1,
        need_help_src_fixed=True,
        report=declared_rep,
    ))
    assert rep_res.outcome == 'next'
    assert rep_res.src_committed is False
    assert report_seen_during_repair == [True]
    assert 'partial src fix plus broken test' in prompt_seen[0]
    assert report_mod.report_path(repo, 'gap_nh').exists()


def test_h05_strict_verify_only_and_scoped_report_deletion(tmp_path: Path, monkeypatch) -> None:
    repo, _cfg = _init_fix_repo(tmp_path / 'h05_repo')
    db = repo / '.alforce' / 'state.db'
    with Store(db) as s:
        s.todo.replace_all([
            todo_v2.Entry(id='gap_x', status='open', kind='e2e_single',
                          fail_type='DIFF', configs=['i4_gfortran']),
            todo_v2.Entry(id='test_gap_x', status='open', kind='unit',
                          fail_type='OTHER', configs=[]),
        ])

    rdir = repo / 'tdd_log'
    rdir.mkdir(parents=True, exist_ok=True)
    sibling_report = rdir / 'test_gap_x_report.json'
    sibling_report.write_text('{"id": "test_gap_x"}', encoding='utf-8')
    gap_report = rdir / 'gap_x_report.json'
    gap_report.write_text('{"id": "gap_x"}', encoding='utf-8')

    # Removing gap_x report must never delete test_gap_x_report.json.
    report_mod.remove_report(repo, 'gap_x')
    assert not gap_report.exists()
    assert sibling_report.exists()

    # A 'fixed' report with empty files_changed AND another validation error must NOT enter verify_only.
    def _bad_fixed_report(*_a, **_kw):
        rp = report_mod.report_path(repo, 'gap_x')
        rp.write_text(json.dumps({
            'schema_version': 99,
            'id': 'wrong_id',
            'conclusion': 'fixed',
            'root_cause': '',
            'files_changed': [],
            'verification': [],
        }), encoding='utf-8')
        return 0

    monkeypatch.setattr(agent_mod, 'run', _bad_fixed_report)
    res = tdd_acts.u_tdd_agent_fix(TddFixInput(
        entry_id='gap_x',
        repo_root=str(repo),
        db_path=str(db),
        attempt=1,
    ))
    assert res.outcome == 'retry'
    assert res.verify_only is False


def test_h06_corrupt_or_missing_config_never_falls_back(tmp_path: Path) -> None:
    util_dir = Path(__file__).resolve().parents[1] / 'util'
    if str(util_dir) not in sys.path:
        sys.path.insert(0, str(util_dir))
    import agent_runner

    with pytest.raises(RuntimeError):
        agent_runner.load_agent_config(config_path=str(tmp_path / 'absent.json'))
    with pytest.raises(RuntimeError):
        agent_runner.list_agent_names(config_path=str(tmp_path / 'absent.json'))


def test_h08_check_resources_catches_duplicate_skills_todo_yml_and_bad_config(tmp_path: Path) -> None:
    from util import check_harness_invariants as gate

    s1 = tmp_path / '.github' / 'skills' / 's1' / 'SKILL.md'
    s2 = tmp_path / '.github' / 'skills' / 's2' / 'SKILL.md'
    rep = tmp_path / '.github' / 'skills' / 'repair-test-case' / 'SKILL.md'
    for p in (s1, s2, rep):
        p.parent.mkdir(parents=True, exist_ok=True)
    s1.write_text('---\nname: dup-name\n---\n', encoding='utf-8')
    s2.write_text('---\nname: dup-name\n---\n[broken](references/missing.md)\n', encoding='utf-8')
    rep.write_text('---\nname: repair-test-case\n---\nRead todo_v2.yml\n', encoding='utf-8')

    cfg = tmp_path / 'configs' / 'config.json'
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({'agent': [], 'prompt': {}}), encoding='utf-8')
    def_cfg = tmp_path / 'configs' / 'default_config.json'
    def_cfg.write_text(
        json.dumps({
            'agent': [{'name': 'a', 'args': ['a']}],
            'agent_roles': {'default': 'a', 'error_to_test': 'missing_p'},
            'prompt': {},
        }),
        encoding='utf-8',
    )

    errs = gate.check_resources(tmp_path)
    assert any('duplicate-skill-name' in e for e in errs)
    assert any('broken-skill-link' in e for e in errs)
    assert any('repair-test-case-contract' in e for e in errs)
    assert any('configs/config.json' in e and 'agent must be a non-empty list' in e for e in errs)
    assert any('configs/config.json' in e and 'missing agent_roles.tdd' in e for e in errs)
    assert any('configs/config.json' in e and 'missing prompt.tdd' in e for e in errs)
    assert any('configs/config.json' in e and 'flow must be a JSON object' in e for e in errs)
    assert any('configs/default_config.json' in e and 'missing agent_roles.tdd' in e for e in errs)
    assert any('configs/default_config.json' in e and 'unknown profile' in e for e in errs)
    assert any('configs/default_config.json' in e and 'missing prompt.tdd' in e for e in errs)
    assert any('configs/default_config.json' in e and 'missing prompt.codereview' in e for e in errs)
    assert any('configs/default_config.json' in e and 'flow must be a JSON object' in e for e in errs)


def test_sparse_config_overlay_validates_against_default_config(tmp_path: Path) -> None:
    """check_resources validates sparse configs/config.json merged atop default_config.json."""
    from util import check_harness_invariants as gate

    repo_root = Path(__file__).resolve().parents[2]
    cfg_dir = tmp_path / 'configs'
    cfg_dir.mkdir(parents=True)
    shutil.copy2(repo_root / 'configs' / 'default_config.json', cfg_dir / 'default_config.json')
    (cfg_dir / 'config.json').write_text(
        json.dumps({'agent_roles': {'tdd': 'agy'}, 'flow': {'tdd': {'codereview': {'enabled': True}}}}),
        encoding='utf-8',
    )
    assert gate.check_resources(tmp_path) == []

    (cfg_dir / 'config.json').write_text(
        json.dumps({'agent_roles': {'tdd': 'nonexistent'}, 'flow': {'edd': {'runtime_mode': 'invalid'}}}),
        encoding='utf-8',
    )
    errs = gate.check_resources(tmp_path)
    assert any('configs/config.json' in e and 'unknown profile' in e for e in errs)
    assert any('configs/config.json' in e and 'flow.edd.runtime_mode' in e for e in errs)

    # Single-field sparse profile override validates cleanly against structured defaults.
    (cfg_dir / 'config.json').write_text(
        json.dumps({'agent': [{'name': 'agy', 'effort': 'high'}]}),
        encoding='utf-8',
    )
    assert gate.check_resources(tmp_path) == []

    # Invalid client name is rejected.
    (cfg_dir / 'config.json').write_text(
        json.dumps({'agent': [{'name': 'bad', 'client': 'unknown'}]}),
        encoding='utf-8',
    )
    errs = gate.check_resources(tmp_path)
    assert any('configs/config.json' in e and 'unsupported agent client' in e for e in errs)

