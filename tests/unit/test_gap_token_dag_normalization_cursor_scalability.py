"""Token DAG normalization scalability tests for multi-choice free-form lines.

Provenance:
  - Trigger stems: ``ActionVector`` (``f113``) and ``AbstractPattern`` (``f134``)
    in ``031-pfunit`` (gFTL ``vector/template.inc``).
  - ``build_source_event_bundle`` finishes in ~1.4s, but
    ``_normalize_expanded_source_items`` stalls in ``token_dag`` because:
    1. Free-form files unconditionally invoke ``_first_fixed_line_continues_at``
       (``_scan_first_fixed_continues`` -> ``provably_implies``) on every choice.
    2. ``normalize_sequence`` checks ``provably_implies(entry_state.guard,
       item.source_guard)`` inside every alternative before the O(1)
       ``can_factor_choice_boundary(branch_state)`` check, and recomputes
       ``provably_implies(true, item.source_guard)`` per forked leaf.
    3. ``factor_branch_outputs`` calls ``arena.or_(...)`` even when every branch
       output is empty, and ``feed_token`` runs ``factor_branch_outputs`` +
       ``collapse`` on every intra-line token without a newline.
    4. ``partial_boundary_lines`` only splits on ``,`` and ``(`` delimiters,
       failing to split after ``)`` (e.g. ``real(kind=REAL64)`` followed by a
       guarded ``, dimension(...)`` choice), multiplying sequential intra-line
       choices into a Cartesian ``_ForkedNormalizationCursor``.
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


def _build_multi_choice_free_form_source() -> str:
    """Synthetic free-form Fortran mirroring gFTL __T_declare_result__ lines."""
    lines = [
        "module m_multi_choice",
        "#ifdef K1",
        "#  define T_TYPE real(kind=4)",
        "#elif defined(K2)",
        "#  define T_TYPE real(kind=8)",
        "#elif defined(K3)",
        "#  define T_TYPE integer(kind=4)",
        "#else",
        "#  define T_TYPE integer(kind=8)",
        "#endif",
        "#ifdef D1",
        "#  define T_DIM , dimension(:)",
        "#elif defined(D2)",
        "#  define T_DIM , dimension(:,:)",
        "#elif defined(D3)",
        "#  define T_DIM , dimension(:,:,:)",
        "#else",
        "#  define T_DIM",
        "#endif",
        "#ifdef A1",
        "#  define T_ATTR , allocatable",
        "#elif defined(A2)",
        "#  define T_ATTR , pointer",
        "#else",
        "#  define T_ATTR",
        "#endif",
        "#define DECL T_TYPE T_DIM T_ATTR",
        "#define DECL_TIGHT T_TYPE/**/T_DIM",
    ]
    for i in range(12):
        lines.append(f"  T_TYPE T_DIM T_ATTR :: x{i}")
        lines.append(f"  T_TYPE T_DIM, intent(in) :: y{i}")
    lines.append("end module m_multi_choice\n")
    return "\n".join(lines)


def _count_choice_leaves(items: tuple[SourceItem, ...]) -> int:
    """Count total alternative leaves across all SourceChoice nodes."""
    total = 0
    for item in items:
        if isinstance(item, SourceChoice):
            for alt in item.alternatives:
                nested = _count_choice_leaves(alt.items)
                total += max(1, nested)
    return total


def test_free_form_sequential_choices_avoid_fixed_lookahead_and_redundant_proofs(
    monkeypatch,
) -> None:
    """Free-form normalization must not call fixed-form continuation scans or redundant proofs."""
    src = _build_multi_choice_free_form_source()
    bundle = build_source_event_bundle(
        src,
        "m_multi_choice.F90",
        lambda _target, _caller: None,
        lambda _path: "",
    )

    pi_calls = [0]
    or_calls = [0]
    orig_pi = GuardArena.provably_implies
    orig_or = GuardArena.or_

    def _count_pi(self: GuardArena, left, right):  # type: ignore[no-untyped-def]
        pi_calls[0] += 1
        return orig_pi(self, left, right)

    def _count_or(self: GuardArena, *guards):  # type: ignore[no-untyped-def]
        or_calls[0] += 1
        return orig_or(self, *guards)

    monkeypatch.setattr(GuardArena, "provably_implies", _count_pi)
    monkeypatch.setattr(GuardArena, "or_", _count_or)

    dag = token_dag_from_source_bundle(bundle, fixed_form=False)

    # Strict checkpoint roundtrip must preserve exact provenance.
    rebuilt = source_checkpoint_from_data(source_checkpoint_to_data(dag), SourceTokenDAG)
    assert rebuilt == dag

    # Before the fix, 24 lines * (4*4*3 arms) triggers >1,200 provably_implies
    # calls (from redundant fixed-form scans, uncached tautology checks, and
    # pre-boundary checks) and >500 arena.or_ calls on empty outputs.
    assert pi_calls[0] <= 120, f"too many provably_implies calls in free-form token_dag: {pi_calls[0]}"
    assert or_calls[0] <= 200, f"too many arena.or_ calls in free-form token_dag: {or_calls[0]}"


def test_close_paren_delimiter_factors_adjacent_macro_choice_without_cartesian_product() -> None:
    """A closing ')' before an adjacent macro choice must split rather than multiply arms."""
    src = "\n".join([
        "module m_close_paren",
        "#define ID(x) x",
        "#ifdef K1",
        "#  define TY real(kind=4)",
        "#elif defined(K2)",
        "#  define TY real(kind=8)",
        "#elif defined(K3)",
        "#  define TY integer(kind=4)",
        "#else",
        "#  define TY integer(kind=8)",
        "#endif",
        "#ifdef D1",
        "#  define DIM , dimension(:)",
        "#elif defined(D2)",
        "#  define DIM , dimension(:,:)",
        "#elif defined(D3)",
        "#  define DIM , dimension(:,:,:)",
        "#else",
        "#  define DIM , dimension(:,:,:,:)",
        "#endif",
        "#define DECL ID(TY)ID(DIM)",
        "  DECL :: b",
        "end module m_close_paren\n",
    ])
    bundle = build_source_event_bundle(
        src,
        "m_close_paren.F90",
        lambda _target, _caller: None,
        lambda _path: "",
    )
    dag = token_dag_from_source_bundle(bundle, fixed_form=False)

    # Strict checkpoint roundtrip must succeed.
    rebuilt = source_checkpoint_from_data(source_checkpoint_to_data(dag), SourceTokenDAG)
    assert rebuilt == dag

    # Extract the choice leaves on the DECL line: if ')' factors the boundary
    # before DIM, TY (4 arms) and DIM (4 arms) stay additive (4 + 4 = 8 leaves),
    # rather than multiplying into 4 * 4 = 16 leaves.
    leaves = _count_choice_leaves(dag.items)
    assert leaves <= 10, f"expected additive choice factoring after ')', got {leaves} leaves"

    # Verify token spelling on the normalized DAG still contains '::' and 'b'.
    flat_tokens = [it.spelling for it in dag.items if isinstance(it, SourceToken)]
    assert "::" in flat_tokens
    assert "b" in flat_tokens
