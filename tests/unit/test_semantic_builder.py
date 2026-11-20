"""Unit tests for SemanticBuilder workspace and compilation GuardArena merge."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CellState,
    DomainState,
    PhaseOrderViolation,
    SemanticBuilder,
    UnsupportedConstructError,
    make_guarded_value,
    merge_source_guard_domains,
    remap_source_guard,
)
from src.hir.semantic_values import (
    CompilationID,
    EntityID,
    EntityKind,
    ExpansionID,
    FileID,
    GuardID,
    NodeID,
    OriginID,
    ScopeID,
    ScopeKind,
    SourceSpan,
    GuardedCase,
)
from src.hir.source_event_builder import (
    source_event_bundle_from_data,
    source_token_dag_from_data,
)
from src.hir.source_model import SourceChoice, SourceFieldName, SourceUnitBodySyntax
from src.hir.source_program_builder import build_source_program
from src.parser.guarded import parse_token_dag
from src.steps.step2_preproc import _build_preproc_file_record


def _build_program(tmp_path: Path, filename: str, source: str):
    path = tmp_path / filename
    path.write_text(source, encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": path.stem, "path": str(path), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    bundle = source_event_bundle_from_data(preproc["source_event_bundle"])
    syntax = parse_token_dag(dag, source_path=str(path), free_format=True)
    return build_source_program(syntax, bundle, dag)


def test_exact_unknown_guard_case_proves_coverage() -> None:
    arena = GuardArena()
    macro_guard = arena.atom(("macro", "FEATURE"), (), ("FEATURE",))
    unresolved_condition = GuardID(("unknown", "unresolved-cpp-condition"))
    domain = arena.and_(macro_guard, unresolved_condition)

    guarded = make_guarded_value(
        arena, domain,
        (GuardedCase(domain, "resolved-target", ()),),
    )

    assert guarded.missing == arena.false()


def test_semantic_builder_domain_freeze_and_post_seal_lockdown() -> None:
    compilation_id = CompilationID("digest", (), (), "sem")
    arena = GuardArena()
    builder = SemanticBuilder(compilation_id, arena.snapshot())
    assert builder.is_sealed is False
    assert builder.domain_state("entities") is DomainState.OPEN

    file_id = FileID(("sample.f90",))
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 8), ExpansionID(None, (), 0))
    node_id = NodeID(origin, ("unit", 0))
    scope_id = ScopeID(file_id, None, ScopeKind.PROGRAM, node_id)
    entity_id = EntityID(EntityKind.DATA, scope_id, node_id, 0)
    key = CellKey(entity_id, "R2", "type")

    builder.add_scope(scope_id)
    assert builder.scopes() == (scope_id,)

    token = builder.freeze_domain("entities", stage_name="collect", completed_pass="scope-collect")
    assert token.stage_name == "collect"
    assert builder.domain_state("entities") is DomainState.FROZEN
    with pytest.raises(PhaseOrderViolation):
        builder.solve_cell(key, "int4", domain="entities")

    builder.solve_cell(key, "int4", domain="types")
    assert builder.get_cell(key).state is CellState.SOLVED

    builder.seal()
    assert builder.is_sealed is True

    with pytest.raises(PhaseOrderViolation):
        builder.domain_state("types")
    with pytest.raises(PhaseOrderViolation):
        builder.get_cell(key)
    with pytest.raises(PhaseOrderViolation):
        builder.solve_cell(key, "int4")
    with pytest.raises(PhaseOrderViolation):
        builder.add_dependency(key, key)
    with pytest.raises(PhaseOrderViolation):
        builder.entities()
    with pytest.raises(PhaseOrderViolation):
        builder.scopes()
    with pytest.raises(PhaseOrderViolation):
        builder.mark_unsupported(key, "R3", "probe", node_id)
    with pytest.raises(PhaseOrderViolation):
        builder.seal()

    err = UnsupportedConstructError("R3", "unsupported probe")
    assert err.family == "R3"


def test_semantic_builder_solves_cells_in_tarjan_scc_dependency_order() -> None:
    compilation_id = CompilationID("digest", (), (), "sem")
    builder = SemanticBuilder(compilation_id, GuardArena().snapshot())
    file_id = FileID(("scc.f90",))
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 5), ExpansionID(None, (), 0))
    node_id = NodeID(origin, ("node", 0))

    a = CellKey(node_id, "R2", "a")
    b = CellKey(node_id, "R2", "b")
    c = CellKey(node_id, "R2", "c")
    d = CellKey(node_id, "R2", "d")

    builder.add_dependency(a, b)
    builder.add_dependency(b, c)
    builder.add_dependency(c, b)
    builder.add_dependency(b, d)

    visited: list[tuple[CellKey, ...]] = []

    def evaluate(scc: tuple[CellKey, ...]) -> None:
        visited.append(scc)
        for item in scc:
            builder.solve_cell(item, item.property)

    sccs = builder.solve_sccs(evaluate)
    assert visited == list(sccs)
    positions = {item: idx for idx, group in enumerate(sccs) for item in group}
    assert positions[d] < positions[b]
    assert positions[b] == positions[c]
    assert positions[b] < positions[a]
    assert builder.get_cell(a).value == "a"


def _first_choice(program) -> SourceChoice:
    for node in program.nodes:
        for f in node.fields:
            if f.name is not SourceFieldName.UNIT_BODY:
                continue
            for item in f.items:
                if isinstance(item, SourceUnitBodySyntax):
                    for body_item in item.source_order:
                        if isinstance(body_item.child, SourceChoice):
                            return body_item.child
    raise AssertionError("missing SourceChoice in unit body")


def test_guarded_choice_after_conditional_undef_keeps_arm_identity(
    tmp_path: Path,
) -> None:
    program = _build_program(
        tmp_path,
        "undef_then_choice.F90",
        "program p\n"
        "#ifdef TOGGLE\n"
        "#undef LOCAL_FLAG\n"
        "#endif\n"
        "#ifdef LOCAL_FLAG\n"
        "  integer :: value\n"
        "#else\n"
        "  real :: value\n"
        "#endif\n"
        "end program p\n",
    )

    choice = _first_choice(program)
    assert len(choice.alternatives) == 2


def test_merge_source_guard_domains_coalesces_only_unmodified_external_macros(
    tmp_path: Path,
) -> None:
    prog_a = _build_program(
        tmp_path,
        "a.F90",
        "program a\n"
        "#ifdef USE_WIDE\n"
        "  integer(8) :: x\n"
        "#else\n"
        "  integer(4) :: x\n"
        "#endif\n"
        "end program a\n",
    )
    prog_b = _build_program(
        tmp_path,
        "b.F90",
        "program b\n"
        "#ifdef USE_WIDE\n"
        "  real(8) :: y\n"
        "#else\n"
        "  real(4) :: y\n"
        "#endif\n"
        "end program b\n",
    )

    merged_snapshot, guard_map = merge_source_guard_domains((prog_a, prog_b))
    merged_arena = GuardArena.from_snapshot(merged_snapshot)

    choice_a = _first_choice(prog_a)
    choice_b = _first_choice(prog_b)
    ma_then = remap_source_guard(choice_a.alternatives[0].guard, 0, guard_map, merged_arena)
    ma_else = remap_source_guard(choice_a.alternatives[1].guard, 0, guard_map, merged_arena)
    mb_then = remap_source_guard(choice_b.alternatives[0].guard, 1, guard_map, merged_arena)
    mb_else = remap_source_guard(choice_b.alternatives[1].guard, 1, guard_map, merged_arena)

    assert merged_arena.equivalent(ma_then, mb_then) is Proof.YES
    assert merged_arena.equivalent(ma_else, mb_else) is Proof.YES
    assert merged_arena.disjoint(ma_then, mb_else) is Proof.YES

    # A macro touched by an in-source conditional #undef/#define must keep per-file identity.
    prog_d = _build_program(
        tmp_path,
        "d.F90",
        "program d\n"
        "#ifdef TOGGLE\n"
        "#undef LOCAL_FLAG\n"
        "#endif\n"
        "#ifdef LOCAL_FLAG\n"
        "  integer :: p\n"
        "#else\n"
        "  real :: p\n"
        "#endif\n"
        "end program d\n",
    )
    prog_e = _build_program(
        tmp_path,
        "e.F90",
        "program e\n"
        "#ifdef LOCAL_FLAG\n"
        "  integer :: q\n"
        "#else\n"
        "  real :: q\n"
        "#endif\n"
        "end program e\n",
    )
    merged_local_snapshot, local_map = merge_source_guard_domains((prog_d, prog_e))
    merged_local_arena = GuardArena.from_snapshot(merged_local_snapshot)

    def _second_or_last_choice(program) -> SourceChoice:
        found: list[SourceChoice] = []
        for node in program.nodes:
            for f in node.fields:
                if f.name is not SourceFieldName.UNIT_BODY:
                    continue
                for item in f.items:
                    if isinstance(item, SourceUnitBodySyntax):
                        for body_item in item.source_order:
                            if isinstance(body_item.child, SourceChoice):
                                found.append(body_item.child)
        assert found
        return found[-1]

    d_then = remap_source_guard(
        _second_or_last_choice(prog_d).alternatives[0].guard,
        0,
        local_map,
        merged_local_arena,
    )
    e_then = remap_source_guard(
        _second_or_last_choice(prog_e).alternatives[0].guard,
        1,
        local_map,
        merged_local_arena,
    )
    assert merged_local_arena.equivalent(d_then, e_then) is Proof.NO
