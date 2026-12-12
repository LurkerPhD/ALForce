"""Unit and Temporal-integration tests for optional OTel tracing (P10)."""

from __future__ import annotations

import asyncio
import json
import socket
import sys
from datetime import timedelta
from pathlib import Path

import pytest

SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_V2))

from temporalio import activity, workflow  # noqa: E402

with workflow.unsafe.imports_passed_through():
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
        InMemorySpanExporter,
    )
    from edd import agent as edd_agent  # noqa: E402
    from orch import client as orch_client  # noqa: E402
    from orch import telemetry  # noqa: E402
    from orch.worker import run_worker  # noqa: E402
    from util.stream_parsers import ClaudeStreamParser, StreamEvent  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


@pytest.fixture(autouse=True)
def _clean_telemetry(monkeypatch):
    monkeypatch.delenv('ALFORCE_OTEL_ENABLED', raising=False)
    monkeypatch.delenv('ALFORCE_OTEL_ENDPOINT', raising=False)
    monkeypatch.delenv('OTEL_EXPORTER_OTLP_ENDPOINT', raising=False)
    telemetry.shutdown_tracing()
    yield
    telemetry.shutdown_tracing()


def test_tracing_disabled_by_default():
    assert telemetry.is_tracing_enabled() is False
    assert telemetry.get_tracer() is None
    assert telemetry.get_temporal_interceptors() == []


def test_otel_agent_tracer_records_tools_usage_and_final():
    exporter = InMemorySpanExporter()
    provider = telemetry.setup_tracing(span_exporter=exporter, use_batch=False)
    assert provider is not None
    assert telemetry.is_tracing_enabled() is True

    parser = ClaudeStreamParser()
    lines = [
        json.dumps({
            'type': 'assistant',
            'message': {
                'content': [
                    {'type': 'tool_use', 'id': 'toolu_1', 'name': 'Read',
                     'input': {'file_path': '/tmp/foo.f90'}},
                ]
            },
        }),
        json.dumps({
            'type': 'user',
            'message': {
                'content': [
                    {'type': 'tool_result', 'tool_use_id': 'toolu_1',
                     'content': 'program p\nend\n', 'is_error': False},
                ]
            },
        }),
        json.dumps({
            'type': 'result',
            'subtype': 'success',
            'is_error': False,
            'result': 'OK',
            'total_cost_usd': 0.0123,
            'usage': {'input_tokens': 120, 'output_tokens': 15},
        }),
    ]

    with telemetry.OtelAgentTracer(
        label='tdd-fix', agent='claude', unit_key='tdd:fix:E1:1'
    ) as otel_tracer:
        for line in lines:
            for ev in parser.parse_line(line):
                otel_tracer.on_event(ev)

    spans = exporter.get_finished_spans()
    by_name = {s.name: s for s in spans}
    assert 'agent.run' in by_name
    assert 'agent.tool.Read' in by_name

    parent = by_name['agent.run']
    child = by_name['agent.tool.Read']
    assert child.context.trace_id == parent.context.trace_id
    assert child.parent is not None
    assert child.parent.span_id == parent.context.span_id

    assert parent.attributes['gen_ai.system'] == 'claude'
    assert parent.attributes['alforce.unit_key'] == 'tdd:fix:E1:1'
    assert parent.attributes['gen_ai.usage.input_tokens'] == 120
    assert parent.attributes['gen_ai.usage.output_tokens'] == 15
    assert parent.attributes['alforce.usage.cost_usd'] == pytest.approx(0.0123)
    assert parent.attributes['alforce.agent.tool_calls'] == 1
    assert parent.attributes['alforce.agent.final_text_len'] == 2
    assert child.attributes['alforce.tool.name'] == 'Read'
    assert child.attributes['alforce.tool.is_error'] is False


def test_otel_agent_tracer_handles_unmatched_and_unclosed_gracefully():
    exporter = InMemorySpanExporter()
    telemetry.setup_tracing(span_exporter=exporter, use_batch=False)

    with telemetry.OtelAgentTracer(label='edge', agent='claude') as otel_tracer:
        # Unmatched result before any call
        otel_tracer.on_event(StreamEvent(
            kind='tool_result', backend='claude', tool_name='Bash',
            tool_call_id='missing', tool_output='err', is_error=True,
        ))
        # Open call never closed before exit
        otel_tracer.on_event(StreamEvent(
            kind='tool_call', backend='claude', tool_name='Grep',
            tool_call_id='open_1', tool_input={'pattern': 'foo'},
        ))

    spans = exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert 'agent.run' in names
    assert 'agent.tool.Bash' in names
    assert 'agent.tool.Grep' in names
    grep_span = next(s for s in spans if s.name == 'agent.tool.Grep')
    assert grep_span.attributes['alforce.tool.unclosed'] is True


@activity.defn(name='u_otel_demo_agent')
def _demo_agent_activity(payload: dict) -> str:
    def _fake_run_agent(prompt, **kwargs):
        cb = kwargs.get('on_event')
        if cb is not None:
            cb(StreamEvent(
                kind='tool_call', backend='claude', tool_name='Read',
                tool_call_id='c1', tool_input={'path': 'demo.f90'},
            ))
            cb(StreamEvent(
                kind='tool_result', backend='claude', tool_name='Read',
                tool_call_id='c1', tool_output='OK', is_error=False,
            ))
            cb(StreamEvent(
                kind='usage', backend='claude',
                usage={'input_tokens': 42, 'output_tokens': 7, 'cost_usd': 0.001},
            ))
            cb(StreamEvent(kind='final', backend='claude', text='OK'))
        return 0

    orig = edd_agent.run_agent
    edd_agent.run_agent = _fake_run_agent
    try:
        rc = edd_agent.run(
            'demo', 'hello', Path(payload['cwd']), agent='claude',
        )
    finally:
        edd_agent.run_agent = orig
    return f'rc={rc}'


@workflow.defn(name='OtelDemoWorkflow', sandboxed=False)
class _OtelDemoWorkflow:
    @workflow.run
    async def run(self, cwd: str) -> str:
        return await workflow.execute_activity(
            'u_otel_demo_agent',
            {'cwd': cwd},
            start_to_close_timeout=timedelta(seconds=30),
        )


def test_unified_trace_tree_across_temporal_workflow_activity_and_agent(tmp_path):
    exporter = InMemorySpanExporter()
    telemetry.setup_tracing(span_exporter=exporter, use_batch=False)
    interceptors = telemetry.get_temporal_interceptors()
    assert len(interceptors) == 1

    port = _free_port()
    ui_port = _free_port()
    address = f'127.0.0.1:{port}'
    db_file = tmp_path / 'temporal.db'
    pid_file = tmp_path / 'temporal.pid'
    orch_client.server_up(
        repo_root=tmp_path,
        address=address,
        ui_port=ui_port,
        db_path=db_file,
        pid_path=pid_file,
    )

    async def _run():
        client = await orch_client.connect_client(address)
        worker_task = asyncio.create_task(
            run_worker(
                client=client,
                task_queue='alforce-otel-test',
                workflows=[_OtelDemoWorkflow],
                activities=[_demo_agent_activity],
                install_signals=False,
            )
        )
        await asyncio.sleep(0.3)
        if worker_task.done():
            worker_task.result()
        try:
            handle = await orch_client.start_workflow(
                client,
                'OtelDemoWorkflow',
                str(tmp_path),
                workflow_id='otel-demo-wf-1',
                task_queue='alforce-otel-test',
            )
            result = await asyncio.wait_for(handle.result(), timeout=15.0)
            assert result == 'rc=0'
        finally:
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass

    try:
        asyncio.run(_run())
    finally:
        orch_client.server_down(repo_root=tmp_path, pid_path=pid_file)

    spans = exporter.get_finished_spans()
    names = [s.name for s in spans]
    assert 'agent.run' in names
    assert 'agent.tool.Read' in names
    assert any('OtelDemoWorkflow' in n for n in names), names
    assert any('u_otel_demo_agent' in n for n in names), names

    agent_span = next(s for s in spans if s.name == 'agent.run')
    tool_span = next(s for s in spans if s.name == 'agent.tool.Read')
    act_span = next(s for s in spans if 'RunActivity:u_otel_demo_agent' in s.name)
    wf_span = next(s for s in spans if 'StartWorkflow:OtelDemoWorkflow' in s.name)

    # Every span across workflow -> activity -> agent.run -> agent.tool.Read
    # shares the exact same trace_id!
    assert len({
        wf_span.context.trace_id,
        act_span.context.trace_id,
        agent_span.context.trace_id,
        tool_span.context.trace_id,
    }) == 1
    assert agent_span.parent is not None
    assert agent_span.parent.span_id == act_span.context.span_id
    assert tool_span.parent is not None
    assert tool_span.parent.span_id == agent_span.context.span_id
