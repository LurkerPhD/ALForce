"""Minimal reproduction for exponential ExpansionID / _identity_key repr() memory blowup.

Provenance:
- Corpus: benchmark/031-pfunit/pFUnit/extern/fArgParse/extern/gFTL-shared/
  src/v1/Integer32Real32Map.F90 (and 80 sibling gFTL v1 template files).
- Evidence: build_pfunit/pipeline.log — a single file jumps from VmRSS=96.5 MiB
  after ``build_source_event_bundle`` to VmRSS=1287.9 MiB after
  ``token_dag_from_source_bundle``, causing ~50 GiB peak across 12 workers.
  ``tracemalloc`` shows 98% of allocations come from
  ``_macro_expansion_token`` -> ``_identity_key(invocation_origin)`` ->
  ``repr(value)``.

Root cause:
``_identity_key(value)`` in ``src/alforce/hir/source_event_builder.py`` returns
``(repr(value),)``, and ``ExpansionID`` stores both ``caller: ExpansionID`` and
``include_origin_key`` constructed via ``_identity_key(origin)`` (for both
nested ``#include`` directives and nested ``#define`` macro expansions, plus
conditional/guard origin keys). Calling ``repr(OriginID)`` recursively formats
both ``ExpansionID.caller`` and ``ExpansionID.include_origin_key`` (and escapes
nested quotes/backslashes at each level), growing memory exponentially
``O(2^k)`` (in practice >2x per level) with include + macro nesting depth ``k``.
"""

from __future__ import annotations

import signal
import time
import tracemalloc
from collections.abc import Callable
from typing import TypeVar

from alforce.hir.semantic_values import ExpansionID
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import (
    SourceChoice,
    SourceEventBundle,
    SourceItem,
    SourceToken,
    SourceTokenDAG,
)

_T = TypeVar("_T")

WATCHDOG_SECONDS = 5
MAX_PEAK_BYTES = 4 * 1024 * 1024  # 4 MiB (O(1)-size keys use < 0.5 MiB)
MAX_SECONDS = 2.0


def _measure_bounded(fn: Callable[[], _T]) -> tuple[_T, float, int]:
    """Run *fn* under a SIGALRM watchdog and return ``(result, seconds, peak_bytes)``."""
    def _on_timeout(_signum: int, _frame: object) -> None:
        raise AssertionError(
            f"operation timed out after {WATCHDOG_SECONDS}s — exponential ExpansionID repr blowup"
        )

    was_tracing = tracemalloc.is_tracing()
    if was_tracing:
        tracemalloc.reset_peak()
    else:
        tracemalloc.start()

    prev_handler = signal.signal(signal.SIGALRM, _on_timeout)
    signal.alarm(WATCHDOG_SECONDS)
    t0 = time.perf_counter()
    try:
        result = fn()
        elapsed = time.perf_counter() - t0
        _cur, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, prev_handler)
        if not was_tracing:
            tracemalloc.stop()
    return result, elapsed, peak_bytes


def _collect_tokens(items: tuple[SourceItem, ...]) -> list[SourceToken]:
    tokens: list[SourceToken] = []
    for item in items:
        if isinstance(item, SourceToken):
            tokens.append(item)
        elif isinstance(item, SourceChoice):
            for alternative in item.alternatives:
                tokens.extend(_collect_tokens(alternative.items))
    return tokens


def _expansion_chain(expansion: ExpansionID) -> list[ExpansionID]:
    chain: list[ExpansionID] = []
    current: ExpansionID | None = expansion
    while current is not None:
        chain.append(current)
        current = current.caller
    return chain


def test_nested_macro_expansion_chain_bounded_memory_and_identity() -> None:
    """Nested #define chain M0->M1->...->M12 must stay bounded and preserve ExpansionID/OriginID."""
    depth = 12
    lines = ["module m_macro_chain", "  implicit none", "#define M0 42"]
    for idx in range(1, depth + 1):
        lines.append(f"#define M{idx} M{idx - 1}")
    lines.extend([
        f"  integer, parameter :: a = M{depth} + M{depth}",
        f"  integer, parameter :: b = M{depth}",
        "end module m_macro_chain",
    ])
    source = "\n".join(lines) + "\n"

    def _run() -> tuple[SourceEventBundle, SourceTokenDAG]:
        bundle = build_source_event_bundle(
            source,
            "macro_chain.F90",
            lambda _name, _parent: None,
            lambda _path: None,
            fixed_form=False,
        )
        dag = token_dag_from_source_bundle(
            bundle, fixed_form=False, fc="gfortran", fpp=True
        )
        return bundle, dag

    (bundle, dag), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    assert dag.diagnostics == ()
    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"nested macro expansion chain (depth={depth}) allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"nested macro expansion chain (depth={depth}) took "
        f"{elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    expanded = [tok for tok in _collect_tokens(dag.items) if tok.spelling == "42"]
    assert len(expanded) == 3

    origins = [tok.origin for tok in expanded]
    expansions = [tok.origin.expansion_id for tok in expanded]
    assert len(set(origins)) == 3
    assert len(set(expansions)) == 3

    for exp in expansions:
        chain = _expansion_chain(exp)
        # M12 -> M11 -> ... -> M0 -> 42 yields 13 macro frames + 1 root frame.
        assert len(chain) == depth + 2
        assert len(set(chain)) == len(chain)

    _bundle2, dag2 = _run()
    expanded2 = [tok for tok in _collect_tokens(dag2.items) if tok.spelling == "42"]
    assert [tok.origin for tok in expanded2] == origins
    assert [hash(tok.origin) for tok in expanded2] == [hash(o) for o in origins]
    assert [tok.origin.expansion_id for tok in expanded2] == expansions
    assert [hash(tok.origin.expansion_id) for tok in expanded2] == [
        hash(e) for e in expansions
    ]


def test_nested_include_chain_bounded_memory_and_identity() -> None:
    """12-level nested #include chain must stay bounded and distinguish repeated leaf includes."""
    depth = 12
    files: dict[str, str] = {}
    for idx in range(depth - 1):
        files[f"/virtual/inc_{idx}.inc"] = f'#include "inc_{idx + 1}.inc"\n'
    files[f"/virtual/inc_{depth - 1}.inc"] = (
        '#include "leaf.inc"\n'
        '#include "leaf.inc"\n'
    )
    files["/virtual/leaf.inc"] = (
        "#ifdef USE_ALT\n"
        "  x = x + 1\n"
        "#else\n"
        "  x = x + 2\n"
        "#endif\n"
    )
    root = (
        "subroutine s_nested_inc(x)\n"
        "  integer, intent(inout) :: x\n"
        '#include "inc_0.inc"\n'
        "end subroutine s_nested_inc\n"
    )

    def _resolve(name: str, _parent: str) -> str | None:
        candidate = f"/virtual/{name}"
        return candidate if candidate in files else None

    def _run() -> tuple[SourceEventBundle, SourceTokenDAG]:
        bundle = build_source_event_bundle(
            root,
            "/virtual/root.F90",
            _resolve,
            files.get,
            fixed_form=False,
        )
        dag = token_dag_from_source_bundle(
            bundle, fixed_form=False, fc="gfortran", fpp=True
        )
        return bundle, dag

    (bundle, dag), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    assert dag.diagnostics == ()
    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"nested #include chain (depth={depth}) allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"nested #include chain (depth={depth}) took "
        f"{elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(choices) == 2
    assert len({choice.continuation_key for choice in choices}) == 2

    ones = [tok for tok in _collect_tokens(dag.items) if tok.spelling == "1"]
    assert len(ones) == 2
    assert ones[0].origin.file_id == ones[1].origin.file_id
    assert ones[0].origin.source_span == ones[1].origin.source_span
    assert ones[0].origin.expansion_id.caller == ones[1].origin.expansion_id.caller
    assert ones[0].origin.expansion_id != ones[1].origin.expansion_id
    assert ones[0].origin != ones[1].origin

    for tok in ones:
        chain = _expansion_chain(tok.origin.expansion_id)
        # root -> inc_0 -> ... -> inc_11 -> leaf yields depth + 2 frames.
        assert len(chain) == depth + 2
        assert len(set(chain)) == len(chain)

    _bundle2, dag2 = _run()
    ones2 = [tok for tok in _collect_tokens(dag2.items) if tok.spelling == "1"]
    assert [tok.origin for tok in ones2] == [tok.origin for tok in ones]
    assert [hash(tok.origin) for tok in ones2] == [hash(tok.origin) for tok in ones]
    choices2 = [item for item in dag2.items if isinstance(item, SourceChoice)]
    assert [c.continuation_key for c in choices2] == [
        c.continuation_key for c in choices
    ]


def test_nested_include_and_macro_combined_bounded_memory_and_identity() -> None:
    """Combined nested #include + nested #define (gFTL v1 shape) must stay bounded."""
    inc_depth = 5
    macro_depth = 7
    files: dict[str, str] = {}
    for idx in range(inc_depth - 1):
        files[f"/virtual/t_{idx}.inc"] = f'#include "t_{idx + 1}.inc"\n'
    leaf_lines = ["#define M0 77"]
    for idx in range(1, macro_depth + 1):
        leaf_lines.append(f"#define M{idx} M{idx - 1}")
    leaf_lines.extend([
        "#ifdef EXTRA_BRANCH",
        f"  integer, parameter :: p1 = M{macro_depth}",
        "#else",
        f"  integer, parameter :: p2 = M{macro_depth}",
        "#endif",
    ])
    files[f"/virtual/t_{inc_depth - 1}.inc"] = "\n".join(leaf_lines) + "\n"
    root = (
        "module m_combined_nesting\n"
        "  implicit none\n"
        '#include "t_0.inc"\n'
        "end module m_combined_nesting\n"
    )

    def _resolve(name: str, _parent: str) -> str | None:
        candidate = f"/virtual/{name}"
        return candidate if candidate in files else None

    def _run() -> tuple[SourceEventBundle, SourceTokenDAG]:
        bundle = build_source_event_bundle(
            root,
            "/virtual/root_combined.F90",
            _resolve,
            files.get,
            fixed_form=False,
        )
        dag = token_dag_from_source_bundle(
            bundle, fixed_form=False, fc="gfortran", fpp=True
        )
        return bundle, dag

    (bundle, dag), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    assert dag.diagnostics == ()
    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"combined include(depth={inc_depth}) + macro(depth={macro_depth}) allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"combined include(depth={inc_depth}) + macro(depth={macro_depth}) took "
        f"{elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    expanded = [tok for tok in _collect_tokens(dag.items) if tok.spelling == "77"]
    assert len(expanded) == 2
    assert expanded[0].origin != expanded[1].origin
    assert expanded[0].origin.expansion_id != expanded[1].origin.expansion_id
    for tok in expanded:
        chain = _expansion_chain(tok.origin.expansion_id)
        # root + inc_depth includes + (macro_depth + 1) macro frames.
        assert len(chain) == 1 + inc_depth + (macro_depth + 1)
        assert len(set(chain)) == len(chain)

    _bundle2, dag2 = _run()
    expanded2 = [tok for tok in _collect_tokens(dag2.items) if tok.spelling == "77"]
    assert [tok.origin for tok in expanded2] == [tok.origin for tok in expanded]
    assert [hash(tok.origin) for tok in expanded2] == [
        hash(tok.origin) for tok in expanded
    ]
