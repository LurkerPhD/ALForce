"""Tests for A09: HIR constant loop classification and structured CppIR expressions."""

from __future__ import annotations

import inspect
from pathlib import Path

from alforce.cpp_ir.expressions import (
    CppConditional,
    CppLiteral,
    CppParenExpr,
    CppUnaryOp,
)
from alforce.cpp_ir.nodes import CppFor, CppForallStmt
from alforce.hir.guards import GuardArena
from alforce.lowering import _stmt_constructs, bound_array
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


def _compile_get_ctx(tmp_path: Path, code: str) -> tuple[PassContext, str]:
    p = tmp_path / "a09_prog.f90"
    p.write_text(code, encoding="utf-8")
    parsed = parse_file_entry({"id": "a09_prog", "path": str(p), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    return ctx, ctx._emitted[str(p)]["cpp"]


def _walk_stmts(stmts):
    for s in stmts:
        yield s
        for attr in ("stmts", "body", "then_body", "else_body"):
            sub = getattr(s, attr, None)
            if isinstance(sub, list):
                yield from _walk_stmts(sub)


def test_step_sign_class_hir_from_constant_and_cpp_ast(tmp_path: Path) -> None:
    for obsolete in ("_step_sign_class", "_is_compile_time_constant_str", "_literal_int_value"):
        assert not hasattr(_stmt_constructs, obsolete), f"obsolete helper {obsolete} still exists"

    ctx, cpp = _compile_get_ctx(
        tmp_path,
        """\
program p
  implicit none
  integer, parameter :: st = -2
  integer :: i, s
  s = 0
  do i = 10, 1, st
    s = s + i
  end do
end program p
""",
    )
    assert "i >= 1" in cpp
    assert "_do_trip_" not in cpp

    bp = ctx.bound_program
    assert bp is not None
    arena = GuardArena()
    nested = CppUnaryOp(op="-", operand=CppParenExpr(inner=CppLiteral(value="2", lit_type="INTEGER")))
    assert _stmt_constructs._step_sign_class_hir(bp, None, arena.true(), arena, nested) == "neg"


def test_do_concurrent_dynamic_step_and_forall_emit_structured_cppir(tmp_path: Path) -> None:
    ctx, _cpp = _compile_get_ctx(
        tmp_path,
        """\
subroutine s(a, n, st)
  implicit none
  integer, intent(inout) :: a(4)
  integer, intent(in) :: n, st
  integer :: i
  do concurrent (i = 1:n:st)
    a(i) = i
  end do
  forall (i = 1:n:2)
    a(i) = a(i) + 1
  end forall
end subroutine s
""",
    )
    tu = ctx._cpp_units[0]
    funcs = [fn for blk in tu.extern_c_blocks for fn in blk.functions]
    fn = next(f for f in funcs if "s" in f.name.lower())
    all_stmts = list(_walk_stmts(fn.body))

    for_stmts = [s for s in all_stmts if isinstance(s, CppFor)]
    assert for_stmts
    assert isinstance(for_stmts[0].cond_obj, CppConditional)
    assert not isinstance(for_stmts[0].cond_obj, CppLiteral)

    fa_stmts = [s for s in all_stmts if isinstance(s, CppForallStmt)]
    assert fa_stmts
    idx = fa_stmts[0].indices[0]
    assert idx.start_expr is not None
    assert idx.end_expr is not None
    assert idx.step_expr is not None


def test_elemental_flat_elem_uses_cpp_method_call(tmp_path: Path) -> None:
    ctx, _cpp = _compile_get_ctx(
        tmp_path,
        """\
program p
  implicit none
  real :: a(3), b(3)
  a = (/ 1.0, 2.0, 3.0 /)
  b = sin(a)
end program p
""",
    )
    assert ctx._cpp_units
    src = inspect.getsource(bound_array)
    assert ".flat_elem(" not in src
    assert 'method="flat_elem"' in src


def test_guarded_multi_arm_parameter_loop_bound_does_not_crash(tmp_path: Path) -> None:
    p = tmp_path / "guarded_param_loop.F90"
    p.write_text(
        """\
program p
  implicit none
#ifdef BIG
  integer, parameter :: n = 8, st = 2
#else
  integer, parameter :: n = 4, st = 1
#endif
  integer :: i, s
  s = 0
  do i = 1, n, st
    s = s + i
  end do
end program p
""",
        encoding="utf-8",
    )
    parsed = parse_file_entry(
        {"id": "guarded_param_loop", "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert "_do_trip_" in cpp

