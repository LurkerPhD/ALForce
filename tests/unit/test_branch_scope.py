"""The conditional-compilation branch scope: Path A preserves every branch with disjoint guards.

A C-preprocessor group is a scope (author's ruling 2026-10-08: one branch ∪ the
text outside every group; branches never visible to each other), and the emitted
C++ keeps every branch when the macro universe is open, or folds to the build's
branch when the external macro candidate universe defines/undefines the macros.

The defect it exists for (016 json-fortran / ``json_kinds.F90``): every branch of
the ``IK`` chain declares ``integer, parameter :: IK = ...``, the build's own
``#else`` says ``int32``, and alforce used to fold the FIRST branch's ``int8``
(1 byte) unconditionally.  In Path A, ``SourceEventBundle`` / ``SourceTokenDAG``
and ``BoundProgram`` evaluate macro states via ``GuardArena`` so the first
branch never blindly wins.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import EntityKind
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    source_token_dag_from_data,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import SourceChoice, SourceToken
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from alforce.steps.step2_preproc import _build_preproc_file_record
from alforce.steps.step3_parse import _parse_file_worker

_CHAIN = """\
module m
  implicit none
#ifdef A
  integer, parameter, public :: IK = 1
#elif B
  integer, parameter, public :: IK = 2
#else
  integer, parameter, public :: IK = 4
#endif
end module m
"""


def _run_pipeline(
    tmp_path: Path,
    body: str,
    *,
    name: str = "t.F90",
    candidate_sets: list[dict] | None = None,
):
    src = tmp_path / name
    src.write_text(body, encoding="utf-8")
    finfo = {
        "id": src.stem,
        "path": str(src),
        "flags": {},
        "external_macro_candidate_sets": candidate_sets or [],
    }
    pre = _build_preproc_file_record(finfo, [str(tmp_path)], "gfortran")
    dag = source_token_dag_from_data(pre["source_token_dag"])
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return ctx, res, dag


def _ik_cases(ctx: PassContext):
    bp = ctx.bound_program
    assert bp is not None
    for ent in bp.entities:
        if ent.entity_id.kind is not EntityKind.DATA:
            continue
        if any(np.emitted_name.lower() == "ik" for np in bp.names_for(ent.entity_id)):
            cv = bp.constant_value(ent.entity_id)
            assert cv is not None
            return bp, cv
    raise AssertionError("IK entity not found in BoundProgram")


def test_only_the_builds_branch_is_active_when_macro_universe_is_complete(tmp_path: Path) -> None:
    """When -UA and -UB are both defined-off in a complete universe, #else (IK=4) wins."""
    ctx, res, _dag = _run_pipeline(
        tmp_path,
        _CHAIN,
        candidate_sets=[{"operations": ["-UA", "-UB"], "candidate_universe_complete": True}],
    )
    assert res.ok, res.diagnostics.errors()
    _bp, cv = _ik_cases(ctx)
    values = [c.value for c in cv.cases]
    assert values == [4], f"expected #else branch IK=4, got {values}"


def test_a_macro_that_is_defined_moves_the_active_branch(tmp_path: Path) -> None:
    """Defining -UA -DB in a complete macro universe selects the #elif B branch (IK=2)."""
    ctx, res, _dag = _run_pipeline(
        tmp_path,
        _CHAIN,
        candidate_sets=[{"operations": ["-UA", "-DB"], "candidate_universe_complete": True}],
    )
    assert res.ok, res.diagnostics.errors()
    _bp, cv = _ik_cases(ctx)
    values = [c.value for c in cv.cases]
    assert values == [2], f"expected #elif B branch IK=2, got {values}"


def test_the_first_branch_does_not_win_over_disjoint_arms(tmp_path: Path) -> None:
    """Under an open symbolic macro universe, all 3 arms stay distinct — IK=1 never wins blindly."""
    ctx, res, _dag = _run_pipeline(tmp_path, _CHAIN, candidate_sets=[])
    assert res.ok, res.diagnostics.errors()
    bp, cv = _ik_cases(ctx)
    arena = GuardArena.from_snapshot(bp.guard_domain)
    values_by_case = [(c.guard, c.value) for c in cv.cases]
    assert {v for _g, v in values_by_case} == {1, 2, 4}
    for i in range(len(values_by_case)):
        for j in range(i + 1, len(values_by_case)):
            assert arena.disjoint(values_by_case[i][0], values_by_case[j][0]) is Proof.YES


def test_a_file_without_a_conditional_has_single_unconditional_case(tmp_path: Path) -> None:
    """No preprocessor group produces a single unconditional case under true."""
    body = "module m\n  implicit none\n  integer, parameter :: IK = 4\nend module m\n"
    ctx, res, dag = _run_pipeline(tmp_path, body)
    assert res.ok, res.diagnostics.errors()
    assert not any(isinstance(item, SourceChoice) for item in dag.items)
    bp, cv = _ik_cases(ctx)
    arena = GuardArena.from_snapshot(bp.guard_domain)
    assert len(cv.cases) == 1
    assert cv.cases[0].value == 4
    assert arena.equivalent(cv.cases[0].guard, arena.true()) is Proof.YES


def test_symbolic_macro_universe_never_drops_unproven_branches(tmp_path: Path) -> None:
    """Without a complete macro universe, #ifdef/#elif/#else arms all remain satisfiable."""
    ctx, res, dag = _run_pipeline(tmp_path, _CHAIN, candidate_sets=[])
    assert res.ok, res.diagnostics.errors()
    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert choices, "expected guarded SourceChoice in SourceTokenDAG"
    arena = GuardArena.from_snapshot(dag.guard_domain)
    for alt in choices[0].alternatives:
        assert arena.satisfiable(alt.guard) is Proof.YES


def test_numbering_with_include_keeps_per_file_origins(tmp_path: Path) -> None:
    """An #include expansion keeps its own FileID so parent line numbers never drift."""
    inc = tmp_path / "inc.inc"
    inc.write_text("  integer :: from_inc1\n  integer :: from_inc2\n", encoding="utf-8")
    body = (
        "module m\n"
        "  implicit none\n"
        '#include "inc.inc"\n'
        "#ifdef A\n"
        "  integer :: k\n"
        "#endif\n"
        "end module m\n"
    )
    main = tmp_path / "t.F90"
    main.write_text(body, encoding="utf-8")
    bundle = build_source_event_bundle(
        body,
        str(main),
        lambda name, including: str(Path(including).parent / name)
        if (Path(including).parent / name).is_file()
        else None,
        lambda path: Path(path).read_text(encoding="utf-8")
        if Path(path).is_file()
        else None,
    )
    dag = token_dag_from_source_bundle(bundle)

    def _collect_tokens(items):
        for item in items:
            if isinstance(item, SourceToken):
                yield item
            elif isinstance(item, SourceChoice):
                for alt in item.alternatives:
                    yield from _collect_tokens(alt.items)

    tokens = list(_collect_tokens(dag.items))
    inc_tok = next(t for t in tokens if t.spelling == "from_inc2")
    k_tok = next(t for t in tokens if t.spelling == "k")
    assert Path(inc_tok.origin.file_id.key[0]).name == "inc.inc"
    assert inc_tok.origin.source_span.start_line == 2
    assert Path(k_tok.origin.file_id.key[0]).name == "t.F90"
    assert k_tok.origin.source_span.start_line == 5


def test_guarded_declarations_stay_isolated_in_bound_program(tmp_path: Path) -> None:
    """Each conditional arm's declarations carry its own guard in BoundProgram."""
    ctx, res, _dag = _run_pipeline(tmp_path, _CHAIN, candidate_sets=[])
    assert res.ok, res.diagnostics.errors()
    bp = ctx.bound_program
    assert bp is not None
    arena = GuardArena.from_snapshot(bp.guard_domain)
    ik_ent = next(
        ent
        for ent in bp.entities
        if ent.entity_id.kind is EntityKind.DATA
        and any(np.emitted_name.lower() == "ik" for np in bp.names_for(ent.entity_id))
    )
    assert len(ik_ent.declarations) >= 1
    decls = ik_ent.declarations
    all_guards = [c.guard for d in decls for c in d.initializer.cases]
    assert len(all_guards) == 3
    for i in range(len(all_guards)):
        for j in range(i + 1, len(all_guards)):
            assert arena.disjoint(all_guards[i], all_guards[j]) is Proof.YES
