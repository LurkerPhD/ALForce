"""Minimal reproduction for GuardArena + updated_macro_slot memory and CPU blowup.

Provenance:
- Corpus: benchmark/031-pfunit/pFUnit/build/extern/fArgParse/extern/gFTL-shared/
  src/v2/map/Integer32Real32Map.F90 (f001), extern/fArgParse/src/ActionVector.F90
  (f113), src/funit/core/AbstractPattern.F90 (f134).
- Evidence: build_pfunit/pipeline.log — f001 stalls in ``build_source_event_bundle``
  (VmRSS 169 MiB @ 15s -> 562 MiB @ 60s -> 3.4 GiB @ 4m; reconvert times out at 15m).

Root causes:
1. ``GuardArena._atoms_cache`` stores ``dict[GuardID, frozenset[str]]`` of 64-byte
   SHA-256 digests per compound guard (67% of heap at 60s on f001) instead of
   per-arena integer bitmasks.
2. ``GuardArena.satisfiable()`` clears the entire ``_sat_cache`` whenever a new
   constraint is added and performs a quadratic ``frozenset`` connected-component
   fixpoint scan over all ``_constraints`` on every query.
3. Propositional solving runs up to 256x ``_evaluate()`` tree walks for <=8 atoms,
   rebuilds occurrence counts across all clauses on every DPLL unit-propagation
   iteration for >8 atoms, and runs a redundant second DPLL solve on
   ``not_(formula)`` in ``_solve_formula()`` even for callers that only test
   ``is Proof.NO`` / ``is not Proof.NO``.
4. ``updated_macro_slot()`` lacks fast-paths for ``guard == true``,
   ``guard == false``, and ``residual == false``.
"""

from __future__ import annotations

import signal
import time
import tracemalloc
from collections.abc import Callable
from typing import TypeVar

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import ExpansionID, FileID, OriginID, SourceSpan
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    updated_macro_slot,
)
from alforce.hir.source_model import (
    ConditionalArmKind,
    MacroForm,
    SourceConditionalArmEvent,
    SourceEventBundle,
    SourceMacroDefinitionValue,
)

_T = TypeVar("_T")

WATCHDOG_SECONDS = 6
MAX_PEAK_BYTES = 8 * 1024 * 1024  # 8 MiB
MAX_SECONDS = 2.0


def _measure_bounded(fn: Callable[[], _T]) -> tuple[_T, float, int]:
    """Run *fn* under a SIGALRM watchdog and return ``(result, seconds, peak_bytes)``."""
    def _on_timeout(_signum: int, _frame: object) -> None:
        raise AssertionError(
            f"operation timed out after {WATCHDOG_SECONDS}s — "
            "GuardArena/updated_macro_slot scalability blowup"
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


def _build_outer_guarded_cascade_source(stages: int = 10) -> str:
    """Build a self-contained gFTL-v2-like guarded #define/#undef cascade.

    Under an outer ``#ifdef OUTER_BUILD_CFG`` / ``#else`` guard, runs *stages*
    cascaded stages with ``#if`` truth/ordering constraints (>50 constraints),
    unknown arithmetic conditions (``U{st} == 2``), and repeated guarded
    ``#undef`` / ``#define`` updates over >100 atoms.
    """
    lines = [
        "module m_guard_scalability",
        "  implicit none",
        "#ifdef OUTER_BUILD_CFG",
        "#  define ACC 1",
        "#  define SLOT_0 1",
    ]
    for st in range(stages):
        lines.extend([
            f"#  if C{st}_0 && C{st}_1",
            "#    undef ACC",
            "#    define ACC 1",
            f"#  elif P{st}_0 > 0",
            "#    undef ACC",
            "#    define ACC 2",
            f"#  elif (U{st} == 2)",
            "#    undef ACC",
            "#    define ACC 3",
            "#  else",
            f"#    ifdef F{st}_0",
            "#      undef ACC",
            "#      define ACC 4",
            "#    endif",
            "#  endif",
            f"#  if P{st}_1 > 0 && C{st}_2",
            "#    undef STAGE_FLAG",
            "#    define STAGE_FLAG 1",
            "#  else",
            "#    ifdef ACC",
            "#      undef STAGE_FLAG",
            "#      define STAGE_FLAG ACC",
            "#    endif",
            "#  endif",
            f"#  if defined(F{st}_1) && (C{st}_0 || (U{st} == 2))",
            "#    undef SLOT_0",
            "#    define SLOT_0 STAGE_FLAG",
            "#  else",
            "#    ifdef STAGE_FLAG",
            "#      undef SLOT_0",
            f"#      define SLOT_0 {st}",
            "#    endif",
            "#  endif",
        ])
    lines.extend([
        "#  ifdef STAGE_FLAG",
        "  integer, parameter :: res_outer = 1",
        "#  else",
        "  integer, parameter :: res_outer = 0",
        "#  endif",
        "#else",
        "#  define ACC 0",
        "#  if ALT_COND > 0",
        "  integer, parameter :: res_outer = 2",
        "#  elif (ALT_UNK == 7)",
        "  integer, parameter :: res_outer = 3",
        "#  else",
        "  integer, parameter :: res_outer = 4",
        "#  endif",
        "#endif",
        "end module m_guard_scalability",
    ])
    return "\n".join(lines) + "\n"


def test_outer_guarded_macro_cascade_bounded_memory_and_time() -> None:
    """10-stage guarded #define/#undef cascade under outer #ifdef/#else must stay bounded."""
    stages = 10
    source = _build_outer_guarded_cascade_source(stages=stages)

    def _run() -> tuple[GuardArena, SourceEventBundle]:
        arena = GuardArena()
        bundle = build_source_event_bundle(
            source,
            "outer_guarded_cascade.F90",
            lambda _name, _parent: None,
            lambda _path: None,
            guard_arena=arena,
            fixed_form=False,
        )
        return arena, bundle

    (arena, bundle), elapsed, peak_bytes = _measure_bounded(_run)

    assert bundle.diagnostics == ()
    snap = arena.snapshot()
    assert len(snap.atoms) >= 100
    assert len(snap.constraints) >= 50
    assert len(snap.unknowns) >= stages

    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"build_source_event_bundle on {stages}-stage outer-guarded cascade allocated "
        f"{peak_bytes / (1024 * 1024):.2f} MiB (limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, "
        f"dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"build_source_event_bundle on {stages}-stage outer-guarded cascade took "
        f"{elapsed:.3f}s (limit {MAX_SECONDS:.1f}s)"
    )

    arm_events = [
        ev for ev in bundle.files[0].events
        if isinstance(ev.payload, SourceConditionalArmEvent)
    ]
    outer_if = arm_events[0]
    outer_else = arm_events[-4]
    alt_if = arm_events[-3]
    alt_elif = arm_events[-2]
    alt_else = arm_events[-1]

    assert outer_if.payload.kind is ConditionalArmKind.IF
    assert outer_else.payload.kind is ConditionalArmKind.ELSE
    assert alt_if.payload.kind is ConditionalArmKind.IF
    assert alt_elif.payload.kind is ConditionalArmKind.ELIF
    assert alt_else.payload.kind is ConditionalArmKind.ELSE

    # Exact Proof.YES / Proof.NO / Proof.UNKNOWN semantics must be preserved.
    assert arena.disjoint(outer_if.guard, outer_else.guard) is Proof.YES
    assert arena.equivalent(
        arena.or_(outer_if.guard, outer_else.guard), arena.true()
    ) is Proof.YES
    assert arena.satisfiable(alt_if.guard) is Proof.YES
    assert arena.satisfiable(alt_elif.guard) is Proof.UNKNOWN
    assert arena.satisfiable(alt_else.guard) is Proof.UNKNOWN
    assert arena.disjoint(alt_if.guard, alt_elif.guard) is Proof.YES
    assert arena.disjoint(alt_elif.guard, alt_else.guard) is Proof.YES
    assert arena.equivalent(
        arena.or_(alt_if.guard, alt_elif.guard, alt_else.guard),
        outer_else.guard,
    ) is Proof.YES


def test_guard_arena_atoms_constraints_dpll_bounded_memory_and_time() -> None:
    """GuardArena with >100 atoms, >50 constraints, and thousands of compound guards stays bounded."""
    def _run() -> tuple[
        GuardArena,
        list[object],
        list[object],
        list[object],
        list[object],
        list[object],
        tuple[object, ...],
    ]:
        arena = GuardArena()
        atoms = [arena.atom(("src", i), ("e", 0), (f"A{i}",)) for i in range(120)]
        unknowns = [
            arena.unknown(("u", i), ("e", 0), (f"U{i} == 2",)) for i in range(16)
        ]

        # Interleave 75+ constraints with satisfiable() queries on unrelated guards
        # to catch full _sat_cache wipes and quadratic constraint component scans.
        m_truths = []
        m_defs = []
        m_pos = []
        for i in range(25):
            mt = arena.macro_truth(("e", 0), f"MT{i}")
            md = arena.macro_defined(("e", 0), f"MT{i}")
            mp = arena.macro_positive(("e", 0), f"MP{i}")
            m_truths.append(mt)
            m_defs.append(md)
            m_pos.append(mp)
            for j in range(10):
                unrelated = arena.and_(atoms[j], atoms[j + 20], atoms[j + 40])
                assert arena.satisfiable(unrelated) is Proof.YES

        selectors = arena.exclusive_selectors(
            ("cfg",), ("e", 0), ("c0", "c1", "c2"), require_cover=True
        )

        # Unsatisfiable 8-atom queries expose 256x _evaluate() tree-walk overhead.
        for k in range(150):
            base = k % 100
            f8 = arena.and_(
                arena.or_(atoms[base], atoms[base + 1]),
                arena.or_(arena.not_(atoms[base]), atoms[base + 1]),
                arena.or_(atoms[base + 2], atoms[base + 3]),
                arena.or_(atoms[base + 4], atoms[base + 5]),
                arena.or_(atoms[base + 6], atoms[base + 7]),
                arena.not_(atoms[base + 1]),
            )
            assert arena.satisfiable(f8) is Proof.NO

        # Thousands of distinct compound guards spanning ~100 atoms expose
        # frozenset[str] blowup in GuardArena._atoms_cache.
        chain = atoms[0]
        for i in range(1, 100):
            chain = arena.and_(chain, atoms[i])
        for i in range(100):
            for j in range(30):
                compound = arena.or_(
                    arena.and_(chain, atoms[100 + (j % 20)]),
                    arena.and_(atoms[i], atoms[100 + ((j + 1) % 20)]),
                )
                arena.satisfiable(compound)

        return arena, atoms, unknowns, m_truths, m_defs, m_pos, selectors

    (
        (arena, atoms, unknowns, m_truths, m_defs, m_pos, selectors),
        elapsed,
        peak_bytes,
    ) = _measure_bounded(_run)

    snap = arena.snapshot()
    assert len(snap.atoms) >= 120
    assert len(snap.constraints) >= 50
    assert len(snap.unknowns) >= 16

    assert peak_bytes <= MAX_PEAK_BYTES, (
        f"GuardArena scalability benchmark allocated {peak_bytes / (1024 * 1024):.2f} MiB "
        f"(limit {MAX_PEAK_BYTES / (1024 * 1024):.1f} MiB, dt={elapsed:.3f}s)"
    )
    assert elapsed <= MAX_SECONDS, (
        f"GuardArena scalability benchmark took {elapsed:.3f}s "
        f"(limit {MAX_SECONDS:.1f}s)"
    )

    # Exact Proof.YES / Proof.NO / Proof.UNKNOWN semantics across constraints,
    # <=8-atom formulas, >8-atom DPLL formulas, and unknown atoms.
    assert arena.satisfiable(arena.and_(m_truths[0], arena.not_(m_defs[0]))) is Proof.NO
    assert arena.implies(m_truths[0], m_defs[0]) is Proof.YES
    mp0_def = arena.macro_defined(("e", 0), "MP0")
    assert arena.satisfiable(arena.and_(m_pos[0], arena.not_(mp0_def))) is Proof.NO
    assert arena.implies(m_pos[0], mp0_def) is Proof.YES
    assert arena.satisfiable(arena.and_(selectors[0], selectors[1])) is Proof.NO
    assert arena.satisfiable(arena.not_(arena.or_(*selectors))) is Proof.NO

    u0 = unknowns[0]
    assert arena.satisfiable(u0) is Proof.UNKNOWN
    assert arena.satisfiable(arena.and_(atoms[0], u0)) is Proof.UNKNOWN
    assert arena.satisfiable(
        arena.and_(m_truths[0], arena.not_(m_defs[0]), u0)
    ) is Proof.NO
    assert arena.satisfiable(
        arena.or_(
            arena.and_(atoms[0], u0),
            arena.and_(arena.not_(atoms[0]), u0),
            arena.not_(u0),
        )
    ) is Proof.YES
    assert arena.implies(
        atoms[0],
        arena.or_(arena.and_(atoms[0], u0), arena.and_(atoms[0], arena.not_(u0))),
    ) is Proof.YES

    # >8-atom DPLL paths with unknown atoms: must never turn UNKNOWN into YES/NO.
    big_conj = arena.and_(*atoms[:12], u0)
    assert arena.satisfiable(big_conj) is Proof.UNKNOWN
    big_unsat = arena.and_(*atoms[:12], m_truths[0], arena.not_(m_defs[0]), u0)
    assert arena.satisfiable(big_unsat) is Proof.NO
    big_taut = arena.or_(
        arena.and_(*atoms[:10], u0),
        arena.not_(arena.and_(*atoms[:10])),
        arena.not_(u0),
    )
    assert arena.satisfiable(big_taut) is Proof.YES


def test_updated_macro_slot_fast_paths_and_unknown_semantics() -> None:
    """updated_macro_slot must handle true/false fast paths, constraints, and unknowns."""
    arena = GuardArena()
    file_id = FileID("slot_fast_paths.F90")
    expansion = ExpansionID(None, ("root", "slot_fast_paths.F90"), 0)
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 1), expansion)
    v1 = SourceMacroDefinitionValue(origin, MacroForm.OBJECT, (), ("1",))
    v2 = SourceMacroDefinitionValue(origin, MacroForm.OBJECT, (), ("2",))
    v3 = SourceMacroDefinitionValue(origin, MacroForm.OBJECT, (), ("3",))

    mt = arena.macro_truth(("e", 0), "M")
    md = arena.macro_defined(("e", 0), "M")
    u = arena.unknown(("u", 0), ("e", 0), ("U == 2",))
    x = arena.atom(("a", 0), ("e", 0), ("X",))

    # Guarded initial update creates residual (!x -> Unknown) + (x -> v1).
    slot = updated_macro_slot(None, origin, "FOO", x, v1, arena)
    assert len(slot) == 2

    # Unconditional guard == true replaces all prior bindings.
    slot_true = updated_macro_slot(slot, origin, "FOO", arena.true(), v2, arena)
    assert len(slot_true) == 1
    assert slot_true[0].guard == arena.true()
    assert slot_true[0].value == v2

    # Dead guard == false preserves old bindings verbatim.
    slot_false = updated_macro_slot(slot_true, origin, "FOO", arena.false(), v3, arena)
    assert slot_false == slot_true

    # Constraint-implied overwrite drops impossible residual (mt & !md is Proof.NO).
    slot_mt = updated_macro_slot(None, origin, "BAR", mt, v1, arena)
    slot_md = updated_macro_slot(slot_mt, origin, "BAR", md, v2, arena)
    assert all(binding.value != v1 for binding in slot_md)
    assert any(
        binding.value == v2 and binding.guard == md for binding in slot_md
    )

    # Overlapping unknown guard keeps both residual (UNKNOWN) and new binding (UNKNOWN).
    slot_u = updated_macro_slot(slot, origin, "FOO", u, v3, arena)
    assert any(
        binding.value == v1 and arena.satisfiable(binding.guard) is Proof.UNKNOWN
        for binding in slot_u
    )
    assert any(
        binding.value == v3 and arena.satisfiable(binding.guard) is Proof.UNKNOWN
        for binding in slot_u
    )
