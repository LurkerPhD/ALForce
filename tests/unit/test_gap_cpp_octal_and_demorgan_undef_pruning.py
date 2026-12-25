"""CPP octal constant folding & De Morgan #ifdef/#undef dead-binding pruning tests.

Provenance:
  - Trigger stem: ``Integer32Real32Map`` (``f001``) in ``031-pfunit``
    (gFTL ``define_derived_macros.inc:76`` and ``undef_derived_macros.inc``).
  - Bug 1: ``_fold_cpp_condition`` passes C octal literals such as
    ``1 << (__T & 07) == 32`` directly to Python's ``ast.parse()``, which raises
    ``SyntaxError`` on ``07``. Every ``#if __T_kind__ == 16/32/64/128`` fails to
    constant-fold and emits an opaque ``('origin', ...)`` atom instead of
    ``TRUE`` / ``FALSE``.
  - Bug 2: ``GuardArena.and_()`` does not apply De Morgan flattening to
    ``not(or(g1, ..., gk))``. On repeated gFTL ``#ifdef X / #undef X / #endif``
    cleanup blocks, ``outside_guard = not_(or_(g1, ..., gk))`` fails to simplify
    ``and_(g_i, outside_guard)`` to ``_FALSE``, leaving dead prior
    ``SourceMacroDefinitionValue`` bindings alive across nested container
    includes until guards exceed ``max_atoms`` and explode.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_event_builder import build_source_event_bundle
from alforce.hir.source_model import SourceMacroDefinitionValue


def test_cpp_octal_literals_constant_fold_in_if_conditions() -> None:
    """C octal literals like 07 and 010 must fold in #if constant expressions."""
    arena = GuardArena()

    # Exact gFTL pattern: __REAL32 = 24 + 5 = 29; 1 << (29 & 07) = 1 << 5 = 32
    t32 = arena.condition(
        ("f", 1), ("e", 0), ("1", "<<", "(", "24", "+", "5", "&", "07", ")", "==", "32"), None
    )
    t16 = arena.condition(
        ("f", 2), ("e", 0), ("1", "<<", "(", "24", "+", "5", "&", "07", ")", "==", "16"), None
    )
    oct10 = arena.condition(
        ("f", 3), ("e", 0), ("010", "==", "8"), None
    )
    oct00 = arena.condition(
        ("f", 4), ("e", 0), ("00", "==", "0"), None
    )
    hex_untouched = arena.condition(
        ("f", 5), ("e", 0), ("0x10", "==", "16"), None
    )

    assert t32 == arena.true()
    assert t16 == arena.false()
    assert oct10 == arena.true()
    assert oct00 == arena.true()
    assert hex_untouched == arena.true()


def test_and_demorgan_eliminates_negated_or_contradiction_and_prunes_ifdef_undef() -> None:
    """and_(g_i, not_(or_(g_1, ..., g_i, ..., g_k))) must simplify directly to FALSE."""
    arena = GuardArena()
    atoms = [arena.atom(("s", i), ("e",), (f"M{i}",)) for i in range(12)]
    arms = [arena.and_(atoms[2 * i], atoms[2 * i + 1]) for i in range(6)]
    union = arena.or_(*arms)
    neg_union = arena.not_(union)

    for arm in arms:
        assert arena.and_(arm, neg_union) == arena.false()

    # End-to-end repeated #ifdef X / #undef X / #endif pattern (as in gFTL
    # define_derived_macros.inc + undef_derived_macros.inc): after each
    # #ifdef M / #undef M / #endif cycle, NO prior SourceMacroDefinitionValue
    # binding of M may remain alive in M's slot.
    lines = ["module m_undef_prune"]
    for round_idx in range(6):
        lines.extend([
            f"#ifdef R{round_idx}_A",
            f"#  define M val_a_{round_idx}",
            f"#elif defined(R{round_idx}_B)",
            f"#  define M val_b_{round_idx}",
            f"#elif defined(R{round_idx}_C)",
            f"#  define M val_c_{round_idx}",
            "#endif",
            "#ifdef M",
            "#  undef M",
            "#endif",
        ])
    lines.append("end module m_undef_prune\n")

    bundle = build_source_event_bundle(
        "\n".join(lines),
        "m_undef_prune.F90",
        lambda _t, _c: None,
        lambda _p: "",
    )
    final_m_slot = None
    for ep in reversed(bundle.macro_epochs):
        for sl in ep.updates:
            if sl.name == "M":
                final_m_slot = sl
                break
        if final_m_slot is not None:
            break
    assert final_m_slot is not None
    live_defs = [
        b for b in final_m_slot.bindings
        if isinstance(b.value, SourceMacroDefinitionValue)
    ]
    assert live_defs == [], f"dead SourceMacroDefinitionValue bindings survived #ifdef/#undef: {len(live_defs)}"

    # Verify the undef guard still preserves open-world UnknownMacroValue semantics
    # when M was never defined in source (M unknown & not defined(M) stays alive).
    rebuilt_arena = GuardArena.from_snapshot(bundle.guard_domain)
    assert all(
        rebuilt_arena.satisfiable(b.guard) is not Proof.NO
        for b in final_m_slot.bindings
    )
