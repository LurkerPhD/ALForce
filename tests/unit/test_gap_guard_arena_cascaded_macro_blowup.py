"""Minimal reproduction for exponential GuardArena / source-event guard memory blowup.

Provenance:
- Corpus: benchmark/031-pfunit/pFUnit/build/extern/fArgParse/extern/gFTL-shared/
  src/v2/map/Integer32Real32Map.F90 (339 bytes, including nested gFTL v2
  parameters/define_derived_macros and undef_derived_macros templates).
- Evidence log: build_pfunit/pipeline.log (190.8s, 7861 MiB RSS / MemoryError
  under 8 GiB RLIMIT_AS; 12 parallel workers caused 48 GiB host OOM).

Root cause:
``GuardID.expression_key`` stores unfolded nested tuple ASTs and
``GuardArena._expr_sort_key`` computes and caches full ``repr(ek)`` strings in
``GuardArena._repr_cache`` on every canonicalizing ``and_`` / ``or_`` sort.
Across cascaded preprocessor directives (``#ifdef`` / ``#if`` / ``#elif`` /
``#else`` / ``#define`` / ``#undef``), ``_RecursiveEventScan._advance_macro`` ->
``updated_macro_slot`` and ``_macro_defined_guard`` repeatedly combine a macro's
prior guard ``G`` with ``not_(G)`` and subsequent conditions. Because each step
duplicates ``G`` in the unfolded expression tree (and in ``repr(ek)``), both
peak heap memory and wall time grow exponentially ``O(2^N)`` (or faster with
``#elif`` branches) in the number of cascaded stages, even for tiny files with
a few dozen macros.
"""

from __future__ import annotations

import signal
import time
import tracemalloc
from collections.abc import Callable
from typing import TypeVar

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import ConditionalArmKind, SourceConditionalArmEvent

_T = TypeVar("_T")

WATCHDOG_SECONDS = 5
MAX_PEAK_BYTES = 4 * 1024 * 1024  # 4 MiB (linear/DAG representation uses < 0.5 MiB)
MAX_SECONDS = 2.0


def _measure_bounded(fn: Callable[[], _T]) -> tuple[_T, float, int]:
    """Run *fn* under a SIGALRM watchdog and return ``(result, seconds, peak_bytes)``."""
    def _on_timeout(_signum: int, _frame: object) -> None:
        raise AssertionError(
            f"operation timed out after {WATCHDOG_SECONDS}s — exponential guard blowup"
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


def test_guard_arena_ite_chain_bounded_memory_and_time() -> None:
    """Irreducible ITE guard DAG g_i = (g_{i-1} & P_i) | (!g_{i-1} & Q_i) must stay bounded."""
    depth = 15

    def _build() -> tuple[GuardArena, object, list[object], list[object]]:
        arena = GuardArena()
        g = arena.atom(("m", 0), ("e", 0), ("X0",))
        p_atoms = []
        q_atoms = []
        for i in range(1, depth + 1):
            p = arena.atom(("p", i), ("e", 0), (f"P{i}",))
            q = arena.atom(("q", i), ("e", 0), (f"Q{i}",))
            p_atoms.append(p)
            q_atoms.append(q)
            g = arena.or_(arena.and_(g, p), arena.and_(arena.not_(g), q))
        return arena, g, p_atoms, q_atoms

    (arena, g, p_atoms, q_atoms), elapsed, peak_bytes = _measure_bounded(_build)

    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"GuardArena ITE chain (depth={depth}) peak heap blew up to "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"GuardArena ITE chain (depth={depth}) took {elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    all_pq = arena.and_(*p_atoms, *q_atoms)
    all_not_pq = arena.and_(*(arena.not_(a) for a in (*p_atoms, *q_atoms)))
    assert arena.satisfiable(g) is Proof.YES
    assert arena.satisfiable(arena.not_(g)) is Proof.YES
    assert arena.implies(all_pq, g) is Proof.YES
    assert arena.implies(all_not_pq, arena.not_(g)) is Proof.YES


def test_cascaded_ifdef_define_bundle_bounded_memory_and_time() -> None:
    """Cascaded #ifdef M{i} / #define M{i+1} / #endif must not blow up GuardArena memory."""
    stages = 16
    lines = ["module m_cascade_define", "  implicit none"]
    for i in range(stages):
        lines.extend([
            f"#ifdef M{i}",
            f"#define M{i + 1}",
            "#endif",
        ])
    lines.extend([
        f"#ifdef M{stages}",
        "  integer, parameter :: res = 1",
        "#else",
        "  integer, parameter :: res = 0",
        "#endif",
        "end module m_cascade_define",
    ])
    source = "\n".join(lines) + "\n"

    def _run() -> tuple[GuardArena, object]:
        arena = GuardArena()
        bundle = build_source_event_bundle(
            source,
            "cascade_define.F90",
            lambda _name, _parent: None,
            lambda _path: None,
            guard_arena=arena,
            fixed_form=False,
        )
        return arena, bundle

    (arena, bundle), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"build_source_event_bundle on {stages}-stage #ifdef/#define chain allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"build_source_event_bundle took {elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    dag = token_dag_from_source_bundle(bundle, fixed_form=False, fc="gfortran", fpp=True)
    assert dag.diagnostics == ()
    arm_events = [
        ev for ev in bundle.files[0].events
        if isinstance(ev.payload, SourceConditionalArmEvent)
    ]
    assert arm_events[-2].payload.kind is ConditionalArmKind.IF
    assert arm_events[-1].payload.kind is ConditionalArmKind.ELSE
    if_guard = arm_events[-2].guard
    else_guard = arm_events[-1].guard
    assert arena.disjoint(if_guard, else_guard) is Proof.YES
    assert arena.equivalent(arena.or_(if_guard, else_guard), arena.true()) is Proof.YES


def test_cascaded_ifdef_elif_undef_bundle_bounded_memory_and_time() -> None:
    """gFTL-like #ifdef/#if/#elif/#else/#define/#undef cascades must stay bounded."""
    stages = 9
    lines = ["module m_cascade_elif_undef", "  implicit none"]
    for i in range(stages):
        lines.extend([
            f"#ifdef X{i}",
            f"#  if defined(A{i})",
            f"#    define X{i + 1} 1",
            f"#  elif defined(B{i})",
            f"#    define X{i + 1} 2",
            "#  else",
            f"#    undef X{i + 1}",
            "#  endif",
            "#else",
            f"#  ifdef C{i}",
            f"#    define X{i + 1} 3",
            "#  else",
            f"#    undef X{i + 1}",
            "#  endif",
            "#endif",
        ])
    lines.extend([
        f"#ifdef X{stages}",
        "  integer, parameter :: res = 1",
        "#else",
        "  integer, parameter :: res = 0",
        "#endif",
        "end module m_cascade_elif_undef",
    ])
    source = "\n".join(lines) + "\n"

    def _run() -> tuple[GuardArena, object]:
        arena = GuardArena()
        bundle = build_source_event_bundle(
            source,
            "cascade_elif_undef.F90",
            lambda _name, _parent: None,
            lambda _path: None,
            guard_arena=arena,
            fixed_form=False,
        )
        return arena, bundle

    (arena, bundle), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"build_source_event_bundle on {stages}-stage #ifdef/#elif/#undef cascade allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"build_source_event_bundle took {elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    arm_events = [
        ev for ev in bundle.files[0].events
        if isinstance(ev.payload, SourceConditionalArmEvent)
    ]
    assert arm_events[-2].payload.kind is ConditionalArmKind.IF
    assert arm_events[-1].payload.kind is ConditionalArmKind.ELSE
    if_guard = arm_events[-2].guard
    else_guard = arm_events[-1].guard
    assert arena.disjoint(if_guard, else_guard) is Proof.YES
    assert arena.equivalent(arena.or_(if_guard, else_guard), arena.true()) is Proof.YES
