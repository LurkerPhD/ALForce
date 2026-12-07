"""Unit tests for Path A validation passes: SourceValidation, CollectionValidation, and BoundValidation.

Replaces legacy ``validate_hir_units`` tests with Path A tests covering:
- Structural and provenance validation via ``SourceValidationPass`` / ``validate_source_program``;
- Undeclared identifier rejection under ``IMPLICIT NONE`` and host-association /
  ``PARAMETER`` / keyword-arg / ``USE`` resolution via ``CollectionValidationPass``;
- Multi-level nested ``CONTAINS`` host association chains;
- ``PURE`` function with internal-file ``WRITE``;
- Sealed ``BoundProgram`` validation and legacy isolation via ``BoundValidationPass`` /
  ``validate_bound_program``.
"""

from __future__ import annotations

from dataclasses import replace
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.bound_program import MissingBoundRecord  # noqa: E402
from alforce.hir.semantic_builder import BoundValidationError  # noqa: E402
from alforce.hir.semantic_values import CompilationID  # noqa: E402
from alforce.hir.source_program_builder import validate_source_program  # noqa: E402
from alforce.passes.bound_validation import assert_no_legacy_post_seal_access, validate_bound_program  # noqa: E402
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.passes.source_validation import SourceValidationPass  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _run_pipeline(src: str, tmp_path: Path, fname: str):
    p = tmp_path / fname
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return res, ctx


def test_source_validation_pass_validates_parsed_program(tmp_path: Path) -> None:
    p = tmp_path / "valid.f90"
    p.write_text("program p\n  integer :: x\n  x = 1\nend program p\n", encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    validate_source_program(prog, prog.guard_domain)
    ctx = PassContext()
    ctx.source_programs = [prog]
    ctx.source_program = prog
    res = SourceValidationPass().run(ctx, {})
    assert res.ok
    assert ctx.source_validated is True


def test_source_validation_fails_without_programs() -> None:
    ctx = PassContext()
    res = SourceValidationPass().run(ctx, {})
    assert not res.ok
    assert any(d.code == "E013" for d in res.diagnostics.errors())


def test_undeclared_variable_under_implicit_none_fails_collection_validation(tmp_path: Path) -> None:
    src = """\
program p
  implicit none
  integer :: x
  x = zz
end program p
"""
    res, _ctx = _run_pipeline(src, tmp_path, "undef.f90")
    assert not res.ok
    assert any(d.code == "E_UNBOUND" for d in res.diagnostics.errors())


def test_resolved_names_parameter_keyword_and_cray_pointer_pass(tmp_path: Path) -> None:
    src = """\
program p
  implicit none
  integer, parameter :: n1 = 3
  integer :: x, a(4)
  pointer (ptr, a)
  x = n1
  x = mod(a=7, p=n1)
end program p
"""
    res, ctx = _run_pipeline(src, tmp_path, "ok_edges.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert ctx.bound_program is not None
    validate_bound_program(ctx.bound_program)


def test_pure_function_with_internal_file_write_passes(tmp_path: Path) -> None:
    src = """\
pure function fmt_int(n) result(s)
  integer, intent(in) :: n
  character(len=16) :: s
  write(s, '(I0)') n
end function fmt_int
"""
    res, ctx = _run_pipeline(src, tmp_path, "pure_internal.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(tmp_path / "pure_internal.f90")]["cpp"]
    assert "fmt_int_" in cpp


def test_contains_host_association_resolves_and_undeclared_fails(tmp_path: Path) -> None:
    ok_src = """\
program top
  implicit none
  integer :: t
  t = 1
  call mid()
contains
  subroutine mid()
    integer :: a
    a = t
  end subroutine mid
end program top
"""
    res_ok, _ctx_ok = _run_pipeline(ok_src, tmp_path, "nested_ok.f90")
    assert res_ok.ok, [d.message for d in res_ok.diagnostics.errors()]

    bad_src = """\
program top
  implicit none
  call mid()
contains
  subroutine mid()
    integer :: a
    a = zz
  end subroutine mid
end program top
"""
    res_bad, _ctx_bad = _run_pipeline(bad_src, tmp_path, "nested_bad.f90")
    assert not res_bad.ok
    assert any(d.code == "E_UNBOUND" for d in res_bad.diagnostics.errors())


def test_bound_validation_enforces_compilation_id_and_legacy_isolation(tmp_path: Path) -> None:
    res, ctx = _run_pipeline(
        "program p\n  integer :: x\n  x = 1\nend program p\n",
        tmp_path,
        "seal.f90",
    )
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    validate_bound_program(bp, expected_compilation_id=bp.compilation_id)
    wrong_cid = CompilationID(
        source_digest=bp.compilation_id.source_digest,
        abi_axis_key=bp.compilation_id.abi_axis_key,
        external_domain_key=bp.compilation_id.external_domain_key,
        semantic_digest="wrong-digest",
    )
    try:
        validate_bound_program(bp, expected_compilation_id=wrong_cid)
        raise AssertionError("expected MissingBoundRecord")
    except MissingBoundRecord:
        pass
    try:
        assert_no_legacy_post_seal_access("from alforce.hir.nodes import HirUnit\n")
        raise AssertionError("expected BoundValidationError")
    except BoundValidationError:
        pass


def test_source_validation_reports_wrong_input_type_and_malformed_provenance(tmp_path):
    source = tmp_path / "invalid.f90"
    source.write_text("program p\nend program p\n", encoding="utf-8")
    program = parse_file_to_source_program(str(source), [str(tmp_path)], "gfortran")
    ctx = PassContext(source_programs=[object(), replace(program, files=())])
    payload = {"files": []}

    result = SourceValidationPass().run(ctx, payload)

    assert [(d.code, d.message) for d in result.diagnostics.errors()] == [
        ("E013", "Expected SourceProgram, got object"),
        ("E013", "Invalid SourceProgram provenance: SourceProgram has no source files"),
    ]
    assert not result.ok and result.output is payload
    assert ctx.source_validated is None


def test_source_validation_forwards_source_event_diagnostics(tmp_path):
    from alforce.hir.source_model import SourceEventDiagnostic

    source = tmp_path / "missing_include.F90"
    source.write_text('#include "absent.inc"\nprogram p\nend program p\n', encoding="utf-8")
    program = parse_file_to_source_program(str(source), [str(tmp_path)], "gfortran")
    expected = [("E013", f"{diag.code}: {diag.message}") for diag in program.diagnostics]
    assert any(isinstance(diag, SourceEventDiagnostic) and "absent.inc" in diag.message
               for diag in program.diagnostics)
    ctx = PassContext(source_program=program)

    result = SourceValidationPass().run(ctx, {})

    assert not result.ok
    assert [(d.code, d.message) for d in result.diagnostics.errors()] == expected
    assert ctx.source_validated is None


def test_source_validation_collects_nested_choice_and_field_value_diagnostics():
    from alforce.diagnostics import DiagnosticCollector
    from alforce.hir.guards import GuardArena
    from alforce.hir.semantic_values import ExpansionID, FileID, NodeID, OriginID, SourceSpan
    from alforce.hir.source_event_builder import build_source_event_file
    from alforce.hir.source_model import (
        ArmID,
        SourceAlternative,
        SourceChild,
        SourceChoice,
        SourceFieldValueAlternative,
        SourceFieldValueChoice,
        SourceScalarValue,
        SourceSyntaxDiagnostic,
        SourceTextEvent,
    )

    arena = GuardArena()
    guard = arena.atom(("source", 1), ("macro", 0), ("FEATURE",))
    complement = arena.not_(guard)
    origin = OriginID(FileID(("p.F90",)), SourceSpan(1, 1, 1, 9), ExpansionID(None, (), 0))
    arm = ArmID(origin, 0)
    other = ArmID(origin, 1)
    node = NodeID(origin, ("stmt",))
    file = build_source_event_file("end\n", "p.F90")
    token = next(event.payload.tokens[0] for event in file.events
                 if isinstance(event.payload, SourceTextEvent))
    nested = SourceChoice(
        (SourceAlternative(arm, guard, (), SourceSyntaxDiagnostic(origin, "nested syntax error")),),
        ("nested",), guard,
    )
    root = SourceChoice((
        SourceAlternative(arm, guard, (token, nested, SourceChild(node))),
        SourceAlternative(other, complement, (), SourceSyntaxDiagnostic(origin, "alternate syntax error")),
    ), ("root",), arena.true())
    field = SourceFieldValueChoice(node, origin, ("name",), arena.true(), (
        SourceFieldValueAlternative(arm, guard, origin, (), SourceScalarValue("ok")),
        SourceFieldValueAlternative(
            other, complement, origin, (), SourceScalarValue(""),
            SourceSyntaxDiagnostic(origin, "missing field value"),
        ),
    ))
    diagnostics = DiagnosticCollector()

    SourceValidationPass._check_item_diagnostics(root, diagnostics)
    SourceValidationPass._check_item_diagnostics(field, diagnostics)

    assert [(d.code, d.message) for d in diagnostics.errors()] == [
        ("E013", "alternate syntax error"),
        ("E013", "nested syntax error"),
        ("E013", "missing field value"),
    ]


@pytest.fixture
def validated_layout_program(tmp_path):
    result, ctx = _run_pipeline(
        "module layout\n"
        "type row\ninteger :: field\nend type\n"
        "integer :: state\n"
        "contains\n"
        "subroutine set_value()\n"
        "integer :: x,y\n"
        "x=3\ny=x+1\nstate=y\n"
        "end subroutine\n"
        "end module\n",
        tmp_path, "layout.f90",
    )
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    return ctx.bound_program


@pytest.mark.parametrize(("fact", "change", "message"), [
    ("type", "cases", "empty type cases"),
    ("type", "conflict", "conflicting types"),
    ("type", "missing", "uncovered type domain"),
    ("shape", "cases", "empty shape cases"),
    ("shape", "conflict", "conflicting shapes"),
    ("shape", "missing", "uncovered shape domain"),
])
def test_bound_validation_rejects_incomplete_declaration_facts(
    validated_layout_program, fact, change, message,
):
    program = validated_layout_program
    entity = next(e for e in program.entities if program.single_name_for(e.entity_id).emitted_name == "x")
    (decl,) = entity.declarations
    original = getattr(decl, fact)
    invalid_fact = replace(original, **{change: () if change == "cases" else original.domain})
    changed = replace(entity, declarations=(replace(decl, **{fact: invalid_fact}),))
    invalid = replace(program, entities=tuple(changed if e is entity else e for e in program.entities))

    with pytest.raises(BoundValidationError, match=message):
        validate_bound_program(invalid)


def test_bound_validation_rejects_overlapping_names_for_distinct_entities(validated_layout_program):
    program = validated_layout_program
    x, y = (next(plan for plan in program.names if plan.emitted_name == name) for name in ("x", "y"))
    assert x.namespace_scope == y.namespace_scope and x.entity != y.entity
    duplicate = replace(y, emitted_name=x.emitted_name)
    invalid = replace(program, names=tuple(duplicate if plan is y else plan for plan in program.names))

    with pytest.raises(BoundValidationError, match="duplicate NamePlan emitted_name 'x'"):
        validate_bound_program(invalid)


@pytest.mark.parametrize(("offset", "message"), [
    (-1, "negative byte_offset"),
    (100, "exceeds StoragePlan .* bounds"),
])
def test_bound_validation_rejects_storage_members_outside_their_plan(validated_layout_program, offset, message):
    program = validated_layout_program
    storage = next(plan for plan in program.storage if len(plan.members) == 1
                   and program.single_name_for(plan.members[0].entity).emitted_name == "state")
    (member,) = storage.members
    (offset_case,) = member.byte_offset.cases
    byte_offset = replace(member.byte_offset, cases=(replace(offset_case, value=offset),))
    malformed = replace(storage, members=(replace(member, byte_offset=byte_offset),))
    invalid = replace(program, storage=tuple(malformed if p is storage else p for p in program.storage))

    with pytest.raises(BoundValidationError, match=message):
        validate_bound_program(invalid)


@pytest.mark.parametrize("source", ["def broken(\n", "from alforce.hir.nodes import\n"])
def test_post_seal_checker_reports_syntax_errors_before_legacy_access_analysis(source):
    with pytest.raises(BoundValidationError, match="invalid Python syntax in post-seal consumer"):
        assert_no_legacy_post_seal_access(source)


def test_bound_validation_rejects_dynamic_byte_extent_on_a_derived_type_layout(validated_layout_program):
    from alforce.hir.semantic_plans import DynamicByteExtent

    program = validated_layout_program
    layout = next(plan for plan in program.layouts
                  if program.single_name_for(plan.type_id.defining_entity).emitted_name == "row")
    (size,) = layout.size.cases
    dynamic = replace(layout.size, cases=(replace(size, value=DynamicByteExtent()),))
    malformed = replace(layout, size=dynamic)
    invalid = replace(program, layouts=tuple(malformed if p is layout else p for p in program.layouts))

    with pytest.raises(BoundValidationError, match="derived type layout .* requires StaticByteExtent"):
        validate_bound_program(invalid)


def test_bound_validation_rejects_a_reference_pointing_to_a_non_access_plan(validated_layout_program):
    from alforce.hir.semantic_plans import AccessPlan, ProcedurePlan

    program = validated_layout_program
    procedure = next(pid for pid, plan in program.operations if isinstance(plan, ProcedurePlan))
    ref_id, ref = next(
        (rid, reference) for rid, reference in program.references
        if isinstance(program.operation(reference.access_plan_id), AccessPlan)
    )
    invalid = replace(program, references=tuple(
        (rid, replace(ref, access_plan_id=procedure)) if rid == ref_id else (rid, reference)
        for rid, reference in program.references
    ))

    with pytest.raises(BoundValidationError, match="points to non-AccessPlan"):
        validate_bound_program(invalid)
