"""The real runner must refuse a task unless its own agent answers OK first."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'util'))
import agent_runner as ar  # noqa: E402


@pytest.fixture
def fake_cli(tmp_path, monkeypatch):
    trace = tmp_path / 'trace.jsonl'
    opts = tmp_path / 'response.json'
    monkeypatch.setenv('RUNNER_INHERITED_MARKER', 'present')
    (tmp_path / 'child' / 'bin').mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    def build(*, name='fake-agent', probe_rc=0, reply='OK', task_rc=0, marker=False, marker_on_stdout=False):
        exe = tmp_path / 'child' / 'bin' / name
        exe.write_text(f'#!{sys.executable}\n' + '''
import json
import os
import sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ['RUNNER_TRACE'], 'a') as log:
    print(json.dumps([args, os.getcwd(), os.environ.get('RUNNER_INHERITED_MARKER')]), file=log)
opts = json.loads(Path(os.environ['RUNNER_OPTIONS']).read_text())
if args[0].startswith('Reply with exactly OK'):
    result = {'status': 'SUCCESS' if not opts['probe_rc'] else 'ERROR',
              'response': opts['reply']}
    if 'stream-json' in args:
        print(json.dumps({'event': 'result', 'result': result}))
    elif '--output-format' in args:
        print(json.dumps(result))
    else:
        print(opts['reply'])
    if opts['probe_rc']:
        print('fixture: backend unavailable', file=sys.stderr)
    sys.exit(opts['probe_rc'])
if opts['marker']:
    print('AGY_ERROR: {"status":"RESOURCE_EXHAUSTED","error_code":429}',
          file=sys.stdout if opts['marker_on_stdout'] else sys.stderr)
else:
    print('fixture task output')
sys.exit(opts['task_rc'])
''', encoding='utf-8')
        exe.chmod(0o700)
        opts.write_text(json.dumps({'probe_rc': probe_rc, 'reply': reply,
                                    'task_rc': task_rc, 'marker': marker,
                                    'marker_on_stdout': marker_on_stdout}), encoding='utf-8')
        return {
            'args': [name, '{prompt}', '--model', 'fixture-model',
                     '--dangerously-skip-permissions', '{continue}'],
            'env': {'PATH': 'bin', 'RUNNER_TRACE': str(trace), 'RUNNER_OPTIONS': str(opts)},
            'cwd': 'child',
            'log_path': tmp_path / 'agent.log',
        }

    def calls():
        return [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []

    return build, calls


def test_successful_probe_uses_same_route_before_task(fake_cli):
    build, calls = fake_cli
    assert ar.run_agent('formal prompt', continue_session=True, **build(name='agy')) == 0
    probe, task = calls()
    assert probe[0][0].startswith('Reply with exactly OK')
    assert task[0][0] == 'formal prompt'
    assert ['--model', 'fixture-model'] == probe[0][1:3] == task[0][1:3]
    assert probe[1:] == task[1:]
    assert probe[2] == 'present'
    assert '--dangerously-skip-permissions' not in probe[0]
    assert '--continue' not in probe[0] and '--continue' in task[0]


def test_agent_env_ignores_legacy_editor_file(fake_cli, tmp_path, monkeypatch):
    build, calls = fake_cli
    legacy = tmp_path / '.vscode' / 'agent.json'
    legacy.parent.mkdir()
    legacy.write_text(json.dumps({'agy_env': {'RUNNER_INHERITED_MARKER': 'legacy'}}))
    monkeypatch.setattr(ar, '_AGENT_CONFIG_PATH', legacy, raising=False)
    monkeypatch.setattr(ar, 'load_agent_config', lambda name: {'name': 'agy'})
    options = build(name='agy')

    assert ar.run_agent('formal prompt', **options) == 0
    assert [call[2] for call in calls()] == ['present', 'present']

    options['env']['RUNNER_INHERITED_MARKER'] = 'explicit'
    assert ar.run_agent('formal prompt', **options) == 0
    assert [call[2] for call in calls()][2:] == ['explicit', 'explicit']


@pytest.mark.parametrize('probe_rc,reply', [(3, 'OK'), (0, 'not OK')])
def test_failed_probe_never_launches_task(fake_cli, probe_rc, reply):
    build, calls = fake_cli
    options = build(probe_rc=probe_rc, reply=reply)
    with pytest.raises(RuntimeError, match='preflight'):
        ar.run_agent('formal prompt', **options)
    assert len(calls()) == 1
    assert 'formal prompt' not in calls()[0][0]
    assert options['log_path'].is_file()
    if probe_rc:
        assert 'fixture: backend unavailable' in options['log_path'].read_text()


def test_failed_formal_call_preserves_error_after_ok_probe(fake_cli):
    build, calls = fake_cli
    options = build(name='agy', task_rc=3, marker=True)
    with pytest.raises(RuntimeError, match='rc=3'):
        ar.run_agent('formal prompt', **options)
    assert len(calls()) == 2
    assert 'RESOURCE_EXHAUSTED' in options['log_path'].read_text()


def test_reported_backend_failure_is_not_success_even_with_zero_rc(fake_cli):
    build, _ = fake_cli
    with pytest.raises(RuntimeError, match='RESOURCE_EXHAUSTED'):
        ar.run_agent('formal prompt', **build(name='agy', marker=True))


def test_agy_stream_json_probe_accepts_documented_result_event(fake_cli):
    build, calls = fake_cli
    options = build(name='agy')
    options['args'].extend(['--output-format', 'stream-json'])
    assert ar.run_agent('formal prompt', **options) == 0
    assert len(calls()) == 2


def test_model_stdout_is_not_an_agy_backend_error(fake_cli):
    build, _ = fake_cli
    assert ar.run_agent('formal prompt',
                        **build(name='agy', marker=True, marker_on_stdout=True)) == 0


def test_missing_executable_reports_preflight_failure(fake_cli):
    build, calls = fake_cli
    options = build()
    options['args'][0] = 'missing-agent'
    with pytest.raises(RuntimeError, match='preflight'):
        ar.run_agent('formal prompt', **options)
    assert calls() == []
