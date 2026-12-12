"""Optional OpenTelemetry / Phoenix-compatible tracing for ALForce (P10).

Tracing is **disabled by default** and has zero impact on the main flow when
inactive or when OpenTelemetry packages are not installed.  Enable it via:

- ``ALFORCE_OTEL_ENDPOINT`` or ``OTEL_EXPORTER_OTLP_ENDPOINT`` (e.g.
  ``http://127.0.0.1:4317`` for gRPC OTLP / Phoenix, or
  ``http://127.0.0.1:6006/v1/traces`` when the HTTP exporter is installed), or
- ``ALFORCE_OTEL_ENABLED=1``, or
- Programmatic :func:`setup_tracing` (e.g. with ``InMemorySpanExporter`` in
  tests).

When active, ``connect_client`` and ``run_worker`` attach
``temporalio.contrib.opentelemetry.TracingInterceptor`` so workflow, activity,
``agent.run``, and ``agent.tool.*`` spans share a single unified trace tree.
"""

from __future__ import annotations

import json
import os
from contextlib import AbstractContextManager
from typing import Any, Callable, Optional

_ENV_ENABLED = 'ALFORCE_OTEL_ENABLED'
_ENV_ENDPOINT = 'ALFORCE_OTEL_ENDPOINT'
_ENV_OTEL_ENDPOINT = 'OTEL_EXPORTER_OTLP_ENDPOINT'
_ENV_SERVICE = 'ALFORCE_OTEL_SERVICE_NAME'
_DEFAULT_SERVICE = 'alforce-harness'
_MAX_ATTR_CHARS = 2048

_ACTIVE_PROVIDER: Any = None
_ACTIVE_TRACER: Any = None


def _env_endpoint() -> str:
    return (
        os.environ.get(_ENV_ENDPOINT, '').strip()
        or os.environ.get(_ENV_OTEL_ENDPOINT, '').strip()
    )


def _env_enabled() -> bool:
    raw = os.environ.get(_ENV_ENABLED, '').strip().lower()
    if raw in ('1', 'true', 'yes', 'on'):
        return True
    if raw in ('0', 'false', 'no', 'off'):
        return False
    return bool(_env_endpoint())


def is_tracing_enabled() -> bool:
    """Return True when OTel tracing is configured or enabled by environment."""
    return _ACTIVE_TRACER is not None or _env_enabled()


def get_tracer(name: str = 'alforce.harness') -> Any:
    """Return the active OpenTelemetry ``Tracer``, or ``None`` if disabled."""
    global _ACTIVE_TRACER
    if _ACTIVE_TRACER is not None:
        return _ACTIVE_TRACER
    if not _env_enabled():
        return None
    setup_tracing()
    return _ACTIVE_TRACER


def _build_otlp_exporter(endpoint: str) -> Any:
    """Build an OTLP span exporter (HTTP if path/available, else gRPC)."""
    wants_http = '/v1/traces' in endpoint
    if wants_http:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter as HttpExporter,
            )
            return HttpExporter(endpoint=endpoint)
        except ImportError:
            pass
    try:
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter as GrpcExporter,
        )
        insecure = not endpoint.lower().startswith('https://')
        return GrpcExporter(endpoint=endpoint, insecure=insecure)
    except ImportError:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter as HttpExporter,
            )
            return HttpExporter(endpoint=endpoint)
        except ImportError:
            return None


def setup_tracing(
    *,
    endpoint: Optional[str] = None,
    service_name: Optional[str] = None,
    span_exporter: Any = None,
    use_batch: Optional[bool] = None,
) -> Any:
    """Initialize OpenTelemetry tracing and return the ``TracerProvider``.

    Returns ``None`` if tracing is disabled or ``opentelemetry-sdk`` is not
    installed.  Never raises on missing optional dependencies.
    """
    global _ACTIVE_PROVIDER, _ACTIVE_TRACER

    eff_endpoint = (endpoint if endpoint is not None else _env_endpoint()).strip()
    if span_exporter is None and not eff_endpoint and not _env_enabled():
        return None

    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import (
            BatchSpanProcessor,
            SimpleSpanProcessor,
        )
    except ImportError:
        return None

    svc = (
        service_name
        or os.environ.get(_ENV_SERVICE, '').strip()
        or _DEFAULT_SERVICE
    )
    provider = TracerProvider(resource=Resource.create({'service.name': svc}))

    exporter = span_exporter
    if exporter is None and eff_endpoint:
        exporter = _build_otlp_exporter(eff_endpoint)

    if exporter is not None:
        batch = (span_exporter is None) if use_batch is None else use_batch
        processor = (
            BatchSpanProcessor(exporter)
            if batch
            else SimpleSpanProcessor(exporter)
        )
        provider.add_span_processor(processor)

    # Set global provider on first init; always retain active provider/tracer
    # locally so re-initialization in tests works cleanly.
    try:
        trace.set_tracer_provider(provider)
    except Exception:
        pass

    _ACTIVE_PROVIDER = provider
    _ACTIVE_TRACER = provider.get_tracer('alforce.harness')
    return provider


def shutdown_tracing() -> None:
    """Flush and shut down the active ``TracerProvider`` (if any)."""
    global _ACTIVE_PROVIDER, _ACTIVE_TRACER
    provider = _ACTIVE_PROVIDER
    _ACTIVE_PROVIDER = None
    _ACTIVE_TRACER = None
    if provider is not None:
        try:
            provider.force_flush(timeout_millis=5000)
        except Exception:
            pass
        try:
            provider.shutdown()
        except Exception:
            pass


def get_temporal_interceptors(
    *,
    tracer: Any = None,
    always_create_workflow_spans: bool = True,
) -> list[Any]:
    """Return Temporal OTel interceptor list when tracing is enabled, else ``[]``."""
    eff_tracer = tracer if tracer is not None else get_tracer()
    if eff_tracer is None:
        return []
    try:
        from temporalio.contrib.opentelemetry import TracingInterceptor
    except ImportError:
        return []
    return [
        TracingInterceptor(
            eff_tracer,
            always_create_workflow_spans=always_create_workflow_spans,
        )
    ]


def _bounded_json(obj: Any) -> str:
    try:
        text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    except Exception:
        text = str(obj)
    if len(text) > _MAX_ATTR_CHARS:
        return text[:_MAX_ATTR_CHARS] + '...(truncated)'
    return text


class OtelAgentTracer(AbstractContextManager):
    """Context manager turning ``StreamEvent`` callbacks into OTel spans.

    Opens a parent ``agent.run`` span (automatically inheriting the current
    OTel context, e.g. from Temporal's ``TracingInterceptor``) and records:
    - child ``agent.tool.<name>`` spans matched by ``call_id`` (``tool_call`` →
      ``tool_result``),
    - ``gen_ai.usage.*`` token/cost attributes from ``usage`` events,
    - final text length / error status from ``final`` events.

    All OTel calls are defensively wrapped so tracing can never fail an agent
    invocation.
    """

    def __init__(
        self,
        *,
        label: str = 'agent',
        agent: str = '',
        unit_key: str = '',
        tracer: Any = None,
    ):
        self._label = label
        self._agent = agent
        self._unit_key = unit_key
        self._tracer = tracer if tracer is not None else get_tracer()
        self._parent_cm: Any = None
        self._parent_span: Any = None
        self._open_tools: dict[str, Any] = {}
        self._tool_count = 0
        self._text_chunks = 0

    @property
    def active(self) -> bool:
        return self._parent_span is not None

    def __enter__(self) -> 'OtelAgentTracer':
        if self._tracer is None:
            return self
        try:
            attrs: dict[str, Any] = {
                'alforce.agent.label': self._label,
            }
            if self._agent:
                attrs['gen_ai.system'] = self._agent
                attrs['alforce.agent.name'] = self._agent
            if self._unit_key:
                attrs['alforce.unit_key'] = self._unit_key
            self._parent_cm = self._tracer.start_as_current_span(
                'agent.run',
                attributes=attrs,
            )
            self._parent_span = self._parent_cm.__enter__()
        except Exception:
            self._parent_cm = None
            self._parent_span = None
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        # Close any tool spans that never received a matching tool_result.
        for span in list(self._open_tools.values()):
            try:
                span.set_attribute('alforce.tool.unclosed', True)
                span.end()
            except Exception:
                pass
        self._open_tools.clear()

        if self._parent_span is not None:
            try:
                self._parent_span.set_attribute('alforce.agent.tool_calls', self._tool_count)
                self._parent_span.set_attribute('alforce.agent.text_chunks', self._text_chunks)
                if exc is not None:
                    self._parent_span.record_exception(exc)
                    self._set_error(self._parent_span, str(exc))
            except Exception:
                pass

        if self._parent_cm is not None:
            try:
                self._parent_cm.__exit__(exc_type, exc, tb)
            except Exception:
                pass
        self._parent_cm = None
        self._parent_span = None
        return False

    @staticmethod
    def _set_error(span: Any, message: str) -> None:
        try:
            from opentelemetry.trace import Status, StatusCode
            span.set_status(Status(StatusCode.ERROR, message[:256]))
        except Exception:
            pass

    def on_event(self, ev: Any) -> None:
        """Consume a ``StreamEvent``; never raises."""
        if self._parent_span is None or self._tracer is None:
            return
        try:
            kind = getattr(ev, 'kind', '')
            if kind == 'tool_call':
                self._handle_tool_call(ev)
            elif kind == 'tool_result':
                self._handle_tool_result(ev)
            elif kind == 'usage':
                self._handle_usage(ev)
            elif kind == 'text':
                self._text_chunks += 1
            elif kind == 'final':
                self._handle_final(ev)
        except Exception:
            pass

    def _handle_tool_call(self, ev: Any) -> None:
        self._tool_count += 1
        tool_name = getattr(ev, 'tool_name', None) or 'unknown'
        call_id = (
            getattr(ev, 'tool_call_id', None)
            or getattr(ev, 'call_id', None)
            or f'call-{self._tool_count}'
        )
        attrs: dict[str, Any] = {
            'alforce.tool.name': tool_name,
            'alforce.tool.call_id': call_id,
        }
        tool_input = getattr(ev, 'tool_input', None)
        if tool_input is not None:
            attrs['alforce.tool.input'] = _bounded_json(tool_input)
        span = self._tracer.start_span(f'agent.tool.{tool_name}', attributes=attrs)
        # Close any previous span with the same call_id to avoid leaks.
        prev = self._open_tools.pop(call_id, None)
        if prev is not None:
            prev.end()
        self._open_tools[call_id] = span

    def _handle_tool_result(self, ev: Any) -> None:
        call_id = getattr(ev, 'tool_call_id', None) or getattr(ev, 'call_id', None) or ''
        span = self._open_tools.pop(call_id, None)
        if span is None and self._open_tools:
            # Fallback: close oldest open tool span if backend omitted call_id.
            oldest_key = next(iter(self._open_tools))
            span = self._open_tools.pop(oldest_key)
        is_error = bool(getattr(ev, 'is_error', False))
        output = getattr(ev, 'tool_output', None)
        if span is None:
            tool_name = getattr(ev, 'tool_name', None) or 'unknown'
            span = self._tracer.start_span(
                f'agent.tool.{tool_name}',
                attributes={'alforce.tool.name': tool_name, 'alforce.tool.unmatched_result': True},
            )
        span.set_attribute('alforce.tool.is_error', is_error)
        if output is not None:
            span.set_attribute('alforce.tool.output_len', len(str(output)))
        if is_error:
            self._set_error(span, str(output or 'tool error'))
        span.end()

    def _handle_usage(self, ev: Any) -> None:
        usage = getattr(ev, 'usage', None)
        if not isinstance(usage, dict):
            return
        in_tok = usage.get('input_tokens')
        out_tok = usage.get('output_tokens')
        cache_read = usage.get('cache_read_input_tokens')
        cost = usage.get('cost_usd') or usage.get('total_cost_usd')
        if isinstance(in_tok, (int, float)):
            self._parent_span.set_attribute('gen_ai.usage.input_tokens', int(in_tok))
        if isinstance(out_tok, (int, float)):
            self._parent_span.set_attribute('gen_ai.usage.output_tokens', int(out_tok))
        if isinstance(cache_read, (int, float)):
            self._parent_span.set_attribute('gen_ai.usage.cache_read_input_tokens', int(cache_read))
        if isinstance(cost, (int, float)):
            self._parent_span.set_attribute('alforce.usage.cost_usd', float(cost))

    def _handle_final(self, ev: Any) -> None:
        text = getattr(ev, 'text', None) or ''
        self._parent_span.set_attribute('alforce.agent.final_text_len', len(text))
        if getattr(ev, 'is_error', False):
            self._set_error(self._parent_span, text or 'agent final error')


def make_otel_event_cb(otel_tracer: OtelAgentTracer) -> Callable[[Any], None]:
    """Return an ``on_event`` callback bound to *otel_tracer*."""
    return otel_tracer.on_event
