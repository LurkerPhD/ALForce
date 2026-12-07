"""Unit tests for Path A ``SourceProgram`` / ``SourceNode`` / ``BoundProgram`` structures.

Replaces legacy ``src/hir/nodes.py`` dataclass tests with Path A tests covering:
- Program units (PROGRAM, SUBROUTINE, FUNCTION, PURE, RESULT, MODULE),
- Declarations and F90 attributes (ALLOCATABLE, INTENT, PRIVATE),
- Statements (Assignment, Call, Goto, DoLoop, Return, Stop, IfBlock, SelectCase, IoStatement, Format),
- Expressions (Literal, Identifier, BinaryOp, UnaryOp, FunctionCall, ArrayRef),
- Schema validation via ``validate_source_node_schema`` and ``validate_source_program``.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.bound_program import BoundProgram  # noqa: E402
from alforce.hir.semantic_plans import ProcedurePlan, ShapeForm, ShapeSpec  # noqa: E402
from alforce.hir.semantic_values import IntentMode  # noqa: E402
from alforce.hir.source_model import (  # noqa: E402
    SourceNodeKind,
    SourceSyntaxClass,
    validate_source_node_schema,
)
from alforce.hir.source_program_builder import validate_source_program  # noqa: E402
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _parse_and_validate(src_text: str, tmp_path: Path, fname: str):
    p = tmp_path / fname
    p.write_text(src_text, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    validate_source_program(prog, prog.guard_domain)
    for node in prog.nodes:
        validate_source_node_schema(node)
    return prog


def _field_scalar(node, key: str):
    for fld in node.fields:
        if fld.field_key == (key,) and fld.items:
            return getattr(fld.items[0], "value", None)
    return None


def test_source_program_units_and_pure_attribute(tmp_path: Path) -> None:
    src = """\
program main_p
  implicit none
  call mysub(1)
end program main_p

subroutine mysub(a)
  integer, intent(in) :: a
end subroutine mysub

pure real function pure_fn(x)
  real, intent(in) :: x
  pure_fn = x + 1.0
end function pure_fn
"""
    prog = _parse_and_validate(src, tmp_path, "units.f90")
    by_sc = {n.syntax_class: [] for n in prog.nodes}
    for n in prog.nodes:
        by_sc[n.syntax_class].append(n)
    assert len(by_sc[SourceSyntaxClass.PROGRAM]) == 1
    assert len(by_sc[SourceSyntaxClass.SUBROUTINE]) == 1
    assert len(by_sc[SourceSyntaxClass.FUNCTION]) == 1
    fn = by_sc[SourceSyntaxClass.FUNCTION][0]
    assert fn.kind is SourceNodeKind.PROGRAM_UNIT
    assert _field_scalar(fn, "is_pure") is True
    assert _field_scalar(by_sc[SourceSyntaxClass.SUBROUTINE][0], "name") == "mysub"


def test_f90_declaration_attributes_survive_to_bound_program(tmp_path: Path) -> None:
    src = """\
module mod_attr
  implicit none
  private :: priv_v
  integer :: priv_v = 1
contains
  subroutine sub_attr(b)
    real, allocatable, intent(out) :: b(:)
    allocate(b(2))
    b = 3.0
  end subroutine sub_attr
end module mod_attr
"""
    p = tmp_path / "attrs.f90"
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
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert isinstance(bp, BoundProgram)
    b_decls = [
        d
        for ent in bp.entities
        for d in ent.declarations
        if any(rc.value.dummy for rc in d.role.cases)
        and any(np.emitted_name == "b" for np in bp.names_for(ent.entity_id))
    ]
    assert b_decls
    assert any(
        isinstance(sc.value, ShapeSpec)
        and any(fc.value is ShapeForm.DEFERRED_SHAPE for fc in sc.value.form.cases)
        for sc in b_decls[0].shape.cases
    )
    proc_plans = [p for _, p in bp.operations if isinstance(p, ProcedurePlan)]
    assert proc_plans
    assert any(
        slot.value.intent is IntentMode.OUT
        for pp in proc_plans
        for fs in pp.formal_slots
        for slot in fs.cases
    )


def test_source_statements_and_expressions_cover_core_syntax_classes(tmp_path: Path) -> None:
    src = """\
subroutine stmts(n, a)
  implicit none
  integer :: n, i, a(4)
  if (n > 0) then
    do i = 1, n
      a(i) = -i + 42
    end do
  elseif (n == 0) then
    goto 100
  else
    select case (n)
    case (-1)
      return
    case default
      stop 1
    end select
  end if
  write(6, 200) a(1)
100 continue
200 format(I5)
end subroutine stmts
"""
    prog = _parse_and_validate(src, tmp_path, "stmts.f90")
    present_classes = {n.syntax_class for n in prog.nodes}
    expected = {
        SourceSyntaxClass.SUBROUTINE,
        SourceSyntaxClass.DECLARATION,
        SourceSyntaxClass.IFBLOCK,
        SourceSyntaxClass.DOLOOP,
        SourceSyntaxClass.ASSIGNMENT,
        SourceSyntaxClass.GOTO,
        SourceSyntaxClass.SELECTCASE,
        SourceSyntaxClass.RETURN,
        SourceSyntaxClass.STOP,
        SourceSyntaxClass.IOSTATEMENT,
        SourceSyntaxClass.FORMAT,
        SourceSyntaxClass.LITERAL,
        SourceSyntaxClass.IDENTIFIER,
        SourceSyntaxClass.BINARYOP,
        SourceSyntaxClass.UNARYOP,
        SourceSyntaxClass.ARRAYREF,
    }
    missing = expected - present_classes
    assert not missing, f"missing SourceSyntaxClass entries: {sorted(m.value for m in missing)}"
