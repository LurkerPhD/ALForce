"""Tests for scratch debris detection/cleanup and agent profile metadata extraction."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))

import agent_runner  # noqa: E402
import check_no_scratch_debris as debris_mod  # noqa: E402
from edd import runner  # noqa: E402


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(['git', 'init'], cwd=repo, check=True, capture_output=True)
    subprocess.run(['git', 'config', 'user.email', 'test@example.com'], cwd=repo, check=True)
    subprocess.run(['git', 'config', 'user.name', 'Test'], cwd=repo, check=True)
    (repo / '.gitignore').write_text('*.mod\nfort.*\n', encoding='utf-8')
    (repo / 'README.md').write_text('ok\n', encoding='utf-8')
    subprocess.run(['git', 'add', '.gitignore', 'README.md'], cwd=repo, check=True)
    subprocess.run(['git', 'commit', '-m', 'init'], cwd=repo, check=True, capture_output=True)


def test_find_debris_detects_gitignored_root_mod_and_fort(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    (repo / 'iface_char_mod.mod').write_text('mod', encoding='utf-8')
    (repo / 'fort.10').write_text('fort', encoding='utf-8')
    (repo / 'probe.f90').write_text('program p\nend\n', encoding='utf-8')

    monkeypatch.setattr(debris_mod, 'ROOT', repo)
    found = dict(debris_mod.find_debris())
    assert 'iface_char_mod.mod' in found
    assert 'fort.10' in found
    assert 'probe.f90' in found
    assert 'README.md' not in found


def test_agent_runner_cleans_new_root_debris_even_on_failure(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    cfg_dir = repo / 'configs'
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / 'default_config.json').write_text(json.dumps({
        'agent': [{'name': 'agy', 'args': ['agy', '--model', 'gemini-helium', '--effort', 'high', '-p', '{prompt}']}],
        'agent_roles': {'default': 'agy'},
    }), encoding='utf-8')

    preexisting = repo / 'preexisting.mod'
    preexisting.write_text('keep', encoding='utf-8')

    monkeypatch.setattr(agent_runner, '_run_probe', lambda *a, **kw: None)

    def _pollute_and_fail(*_a, **_kw):
        (repo / 'mt.mod').write_text('mod', encoding='utf-8')
        (repo / 'fort.11').write_text('unit', encoding='utf-8')
        (repo / 'scratch.f90').write_text('end\n', encoding='utf-8')
        raise agent_runner.AgentCallFailed('boom')

    monkeypatch.setattr(agent_runner, '_run_task', _pollute_and_fail)

    with pytest.raises(agent_runner.AgentCallFailed, match='boom'):
        agent_runner.run_agent('hi', cwd=str(repo), repo_root=repo)

    assert not (repo / 'mt.mod').exists()
    assert not (repo / 'fort.11').exists()
    assert not (repo / 'scratch.f90').exists()
    assert preexisting.exists()


def test_runner_run_all_cleans_root_unit_test_debris(tmp_path, monkeypatch):
    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    preexisting = repo / 'keep.mod'
    preexisting.write_text('keep', encoding='utf-8')

    monkeypatch.setattr(runner, 'PROJECT_ROOT', repo)
    monkeypatch.setattr(runner, 'classify_test', lambda _name: runner.KIND_UNIT)

    def _fake_unit(name):
        (repo / 'mod_a.mod').write_text('created by gfortran', encoding='utf-8')
        return runner.RunResult(test=name, fc='unit', int8=False, status=runner.PASS, elapsed=0.1)

    monkeypatch.setattr(runner, '_run_unit_test', _fake_unit)
    res = runner.run_all(['unit_x'])
    assert len(res) == 1
    assert not (repo / 'mod_a.mod').exists()
    assert preexisting.exists()


def test_runner_run_all_cleans_root_build_test_debris(tmp_path, monkeypatch):
    from flow import run as flow_run

    repo = tmp_path / 'repo'
    _init_git_repo(repo)
    preexisting = repo / 'keep.mod'
    preexisting.write_text('keep', encoding='utf-8')

    monkeypatch.setattr(runner, 'PROJECT_ROOT', repo)
    monkeypatch.setattr(runner, 'classify_test', lambda _name: runner.KIND_E2E_MULTI)

    def _polluting_flow_run(*_a, **_kw):
        (repo / 'branch_oop_mod.mod').write_text('mod from build test', encoding='utf-8')
        raise RuntimeError('simulated build failure')

    monkeypatch.setattr(flow_run, 'run_all', _polluting_flow_run)
    with pytest.raises(RuntimeError, match='simulated build failure'):
        runner.run_all(['bound_pipeline_runtime'])

    assert not (repo / 'branch_oop_mod.mod').exists()
    assert preexisting.exists()


def test_describe_agent_profile_extracts_client_model_effort(tmp_path, monkeypatch):
    agy_meta = agent_runner.describe_agent_profile({
        'name': 'agy',
        'args': ['agy', '--model', 'gemini-helium', '--effort', 'high', '-p', '{prompt}'],
    })
    assert agy_meta == {
        'profile': 'agy',
        'client': 'agy',
        'model': 'gemini-helium',
        'effort': 'high',
    }

    neon_meta = agent_runner.describe_agent_profile({
        'name': 'agy-neon-high',
        'args': ['agy', '--model', 'gemini-4-neon-high', '-p', '{prompt}'],
    })
    assert neon_meta == {
        'profile': 'agy-neon-high',
        'client': 'agy',
        'model': 'gemini-4-neon',
        'effort': 'high',
    }

    orch_meta = agent_runner.describe_agent_profile({
        'name': 'agy-orch-neon-helium-high',
        'args': [
            'agy', '--model', 'gemini-pro-orchestrator-neon',
            '--settings',
            '{"orchestrator":{"planner":"Gemini Neon (High)","executor":"Gemini Helium (High)"}}',
            '-p', '{prompt}',
        ],
    })
    assert orch_meta == {
        'profile': 'agy-orch-neon-helium-high',
        'client': 'agy',
        'model': 'gemini-pro-orchestrator-neon (Gemini Neon (High) + Gemini Helium (High))',
        'effort': 'high',
    }

    codex_explicit = agent_runner.describe_agent_profile({
        'name': 'codex-astra-6.3-medium',
        'args': [
            'codex', 'exec', '-m', 'gpt-6.3-astra',
            '--config', 'model_reasoning_effort="medium"', '{prompt}',
        ],
    })
    assert codex_explicit == {
        'profile': 'codex-astra-6.3-medium',
        'client': 'codex',
        'model': 'gpt-6.3-astra',
        'effort': 'medium',
    }

    codex_home = tmp_path / 'codex_home'
    codex_home.mkdir()
    (codex_home / 'config.toml').write_text(
        'model = "gpt-5.4"\n'
        'model_reasoning_effort = "xhigh"\n'
        '[profiles.other]\n'
        'model = "ignored"\n',
        encoding='utf-8',
    )
    monkeypatch.setenv('CODEX_HOME', str(codex_home))
    codex_default = agent_runner.describe_agent_profile({
        'name': 'codex',
        'args': ['codex', 'exec', '{prompt}'],
    })
    assert codex_default == {
        'profile': 'codex',
        'client': 'codex',
        'model': 'gpt-5.4',
        'effort': 'xhigh',
    }


def test_describe_agent_profile_handles_structured_profiles_without_args(tmp_path, monkeypatch):
    monkeypatch.setenv('CODEX_HOME', str(tmp_path / 'empty_codex'))
    assert agent_runner.describe_agent_profile({
        'name': 'agy',
        'client': 'agy',
        'model': 'gemini-helium',
        'effort': 'medium',
    }) == {
        'profile': 'agy',
        'client': 'agy',
        'model': 'gemini-helium',
        'effort': 'medium',
    }
    assert agent_runner.describe_agent_profile({
        'name': 'agy-orch',
        'client': 'agy',
        'model': 'gemini-pro-orchestrator-neon',
        'orchestrator': {
            'planner': 'Gemini Neon (High)',
            'executor': 'Gemini Helium (High)',
        },
    }) == {
        'profile': 'agy-orch',
        'client': 'agy',
        'model': 'gemini-pro-orchestrator-neon (Gemini Neon (High) + Gemini Helium (High))',
        'effort': 'high',
    }
    assert agent_runner.describe_agent_profile({
        'name': 'codex-custom',
        'client': 'codex',
        'executable': '/opt/bin/my-codex',
        'model': 'gpt-6.3-astra',
        'effort': 'medium',
    }) == {
        'profile': 'codex-custom',
        'client': 'codex',
        'model': 'gpt-6.3-astra',
        'effort': 'medium',
    }
    assert agent_runner.describe_agent_profile({
        'name': 'claude-sonnet',
        'client': 'claude',
        'model': 'sonnet',
        'effort': 'high',
    }) == {
        'profile': 'claude-sonnet',
        'client': 'claude',
        'model': 'sonnet',
        'effort': 'high',
    }
