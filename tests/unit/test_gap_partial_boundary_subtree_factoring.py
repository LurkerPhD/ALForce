"""Per-subtree partial boundary factoring tests for mixed safe/unsafe siblings.

Provenance:
  - Trigger stem: ``Integer32Real32Map`` (``f001``) in ``031-pfunit``.
  - On gFTL ``__T_declare_component__`` lines, 956/992 forked leaves end in ')'
    (safe token boundary) while 36 sibling leaves end in a bare identifier
    (e.g. ``complex``). Because ``factor_partial_boundary`` previously required
    ``all(safe(branch.state))`` across the entire tree, those 36 sibling leaves
    blocked all 956 safe leaves from flushing and collapsing before the next
    27-arm ``__T_dimension_component__`` choice, multiplying 992 * 27 = 26,730
    leaves on a single line.
"""

from __future__ import annotations

from alforce.hir.guards import GuardArena
from alforce.hir.source_checkpoint import (
    source_checkpoint_from_data,
    source_checkpoint_to_data,
)
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import SourceChoice, SourceItem, SourceToken, SourceTokenDAG


def _count_choice_leaves(items: tuple[SourceItem, ...]) -> int:
    total = 0
    for item in items:
        if isinstance(item, SourceChoice):
            for alt in item.alternatives:
                nested = _count_choice_leaves(alt.items)
                total += max(1, nested)
    return total


def _project_tokens(
    items: tuple[SourceItem, ...],
    arena: GuardArena,
    active: object,
) -> list[str]:
    """Project the exact token spellings visible under one concrete guard."""
    out: list[str] = []
    for item in items:
        if isinstance(item, SourceToken):
            out.append(item.spelling)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                if arena.may_be_satisfiable(arena.and_(active, alt.guard)):  # type: ignore[arg-type]
                    out.extend(_project_tokens(alt.items, arena, active))
    return out


def test_partial_boundary_factors_safe_subtrees_despite_unsafe_sibling() -> None:
    """Safe ')' subtrees must collapse before a following choice even if a sibling ends in an identifier."""
    src = "\n".join([
        "module m_mixed_subtree",
        "#define ID(x) x",
        "#ifdef USE_TYPE",
        "#  ifdef K1",
        "#    define HEAD type(t1)",
        "#  elif defined(K2)",
        "#    define HEAD type(t2)",
        "#  elif defined(K3)",
        "#    define HEAD type(t3)",
        "#  else",
        "#    define HEAD type(t4)",
        "#  endif",
        "#else",
        "#  define HEAD complex",
        "#endif",
        "#ifdef D1",
        "#  define TAIL , dimension(:)",
        "#elif defined(D2)",
        "#  define TAIL , dimension(:,:)",
        "#elif defined(D3)",
        "#  define TAIL , dimension(:,:,:)",
        "#else",
        "#  define TAIL , dimension(:,:,:,:)",
        "#endif",
        "#define DECL ID(HEAD)ID(TAIL)",
        "  DECL :: x",
        "end module m_mixed_subtree\n",
    ])
    bundle = build_source_event_bundle(
        src,
        "m_mixed_subtree.F90",
        lambda _t, _c: None,
        lambda _p: "",
    )
    dag = token_dag_from_source_bundle(bundle, fixed_form=False)

    # Strict checkpoint roundtrip must preserve exact provenance.
    rebuilt = source_checkpoint_from_data(source_checkpoint_to_data(dag), SourceTokenDAG)
    assert rebuilt == dag

    # Without per-subtree factoring, USE_TYPE's 4 arms (all ending in ')') are
    # blocked by the '#else complex' sibling and multiply 4 * 4 = 16 + 4 = 20
    # leaves. With per-subtree factoring, USE_TYPE collapses 4 -> 1 cursor
    # before TAIL, keeping total leaves additive (4 + 4 + 4 = 12).
    leaves = _count_choice_leaves(dag.items)
    assert leaves <= 14, f"expected per-subtree factoring to avoid 4*4 product, got {leaves} leaves"

    # Verify exact token projection under both USE_TYPE (safe) and !USE_TYPE (unsafe) arms.
    arena = GuardArena.from_snapshot(dag.guard_domain)
    by_name = {
        a.source_key[-1]: arena.atom(a.source_key, a.epoch_key, a.tokens)
        for a in dag.guard_domain.atoms
        if a.source_key[0] == "macro-defined"
    }
    cfg_type = arena.and_(
        by_name["USE_TYPE"], arena.not_(by_name["K1"]), by_name["K2"], by_name["D1"]
    )
    toks_type = [t for t in _project_tokens(dag.items, arena, cfg_type) if t.strip()]
    expected_type = ["type", "(", "t2", ")", ",", "dimension", "(", ":", ")", "::", "x"]
    assert any(
        toks_type[i : i + len(expected_type)] == expected_type
        for i in range(len(toks_type))
    ), f"missing expected type(t2) tokens in {toks_type}"

    cfg_bare = arena.and_(
        arena.not_(by_name["USE_TYPE"]),
        arena.not_(by_name["D1"]),
        arena.not_(by_name["D2"]),
        by_name["D3"],
    )
    toks_bare = [t for t in _project_tokens(dag.items, arena, cfg_bare) if t.strip()]
    expected_bare = ["complex", ",", "dimension", "(", ":", ",", ":", ",", ":", ")", "::", "x"]
    assert any(
        toks_bare[i : i + len(expected_bare)] == expected_bare
        for i in range(len(toks_bare))
    ), f"missing expected complex tokens in {toks_bare}"
