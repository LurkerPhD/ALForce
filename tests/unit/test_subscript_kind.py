"""Path A array subscript decoding and vector-subscript rank preservation.

F2018 9.5.3.2.2 removes a dimension for a SCALAR subscript, whereas 9.5.3.3
makes an array-valued (vector) subscript keep its dimension exactly as a
triplet does: ``c = matmul(a(:, v), b(v, :))`` must type both operands as
rank 2 and emit rank-2 ``matmul``.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_builder import source_array_subscripts  # noqa: E402
from alforce.hir.semantic_plans import IntrinsicCallPlan, NoShape, ShapeSpec  # noqa: E402
from alforce.hir.source_model import SourceSyntaxClass  # noqa: E402
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _run_pipeline(src: str, tmp_path: Path, fname: str):
    p = tmp_path / fname
    p.write_text(src, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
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
    return prog, ctx.bound_program, ctx._emitted[str(p)]["cpp"]


def test_source_array_subscripts_decodes_triplet_vector_and_scalar(tmp_path: Path) -> None:
    src = """\
subroutine s(a, v)
  integer :: a(3, 3), v(2)
  a(:, v) = 1
  a(1, 2) = 5
  a(1:3:2, 1) = 0
end subroutine s
"""
    p = tmp_path / "sub_decode.f90"
    p.write_text(src, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    arr_refs = [n for n in prog.nodes if n.syntax_class is SourceSyntaxClass.ARRAYREF]
    decoded = [source_array_subscripts(n) for n in arr_refs]
    assert len(decoded) == 3
    assert decoded[0] is not None
    assert decoded[0][0] == "a"
    assert decoded[0][1][0].is_range is True
    assert decoded[0][1][1].is_range is False
    assert decoded[0][1][1].expr_node is not None
    assert decoded[1] is not None
    assert all(not sp.is_range for sp in decoded[1][1])
    assert decoded[2] is not None
    assert decoded[2][1][0].is_range is True
    assert decoded[2][1][0].step_node is not None


def test_vector_subscript_keeps_dimension_in_matmul(tmp_path: Path) -> None:
    """``c = matmul(a(:, v), b(v, :))`` keeps rank 2 on both operands and result."""
    src = """\
program p
  implicit none
  real :: a(3, 2), b(2, 4), c(3, 4)
  integer :: v(2)
  a = 1.0
  b = 2.0
  v = (/ 1, 2 /)
  c = matmul(a(:, v), b(v, :))
  print *, c(1, 1)
end program p
"""
    _prog, bp, cpp = _run_pipeline(src, tmp_path, "vec_matmul.f90")
    assert bp is not None
    matmul_plans = [
        p for _, p in bp.operations
        if isinstance(p, IntrinsicCallPlan)
        and any(c.value.intrinsic_name.lower() == "matmul" for c in p.variant.cases)
    ]
    assert len(matmul_plans) == 1
    var = matmul_plans[0].variant.cases[0].value
    assert len(var.arg_shapes) == 2
    assert isinstance(var.arg_shapes[0], ShapeSpec)
    assert var.arg_shapes[0].rank.cases[0].value == 2
    assert isinstance(var.arg_shapes[1], ShapeSpec)
    assert var.arg_shapes[1].rank.cases[0].value == 2
    assert isinstance(var.result_shape, ShapeSpec)
    assert var.result_shape.rank.cases[0].value == 2
    assert "f2c::matmul(" in cpp


def test_element_reference_reduces_to_scalar_rank_zero(tmp_path: Path) -> None:
    """``x = a(1, 2)`` reduces rank-2 array reference to scalar (NoShape)."""
    src = """\
program p
  implicit none
  integer :: a(3, 3), x
  a = 5
  x = a(1, 2)
end program p
"""
    _prog, bp, _cpp = _run_pipeline(src, tmp_path, "elem_scalar.f90")
    assert bp is not None
    shape_map = dict(bp.expr_guarded_shapes)
    arr_nodes = [
        bn for bn in bp.nodes
        if bn.syntax.source.syntax_class in (
            SourceSyntaxClass.ARRAYREF,
            SourceSyntaxClass.FUNCTIONCALL,
        )
        and bn.node_id in shape_map
    ]
    assert len(arr_nodes) == 1
    for case in shape_map[arr_nodes[0].node_id].cases:
        assert isinstance(case.value, NoShape) or (
            isinstance(case.value, ShapeSpec) and case.value.rank.cases[0].value == 0
        )
