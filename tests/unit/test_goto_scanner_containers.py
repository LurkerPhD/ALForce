"""A GOTO anywhere in a construct must be visible to the label scanners.

Covers both:
1. The CppIR walker ``src.cpp_ir.analysis.body_has_goto_to`` (which reads
   ``cpp_stmt_body_attrs`` across ``CppWhereStmt``, ``CppElsewhere``,
   ``CppForallStmt``, ``CppLambda``, ``CppCompound``, ``CppFor``, ``CppWhile``,
   ``CppIf``);
2. Path A ``SourceProgram`` traversal via ``iter_source_nested_stmt_ids`` and
   ``SOURCE_CONSTRUCT_BODY_FIELDS`` + end-to-end ``create_full_pipeline()``
   lowering of ``GOTO`` inside ``SELECT CASE`` (``CASE DEFAULT``), ``WHERE``,
   ``ELSEWHERE``, and ``DO`` loops so terminal labels are never stripped.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.cpp_ir.analysis import body_has_goto_to  # noqa: E402
from alforce.cpp_ir.cpp_types import CppFundamentalType  # noqa: E402
from alforce.cpp_ir.nodes import (  # noqa: E402
    CppCompound,
    CppElsewhere,
    CppFor,
    CppForallStmt,
    CppGoto,
    CppIf,
    CppLambda,
    CppVarDecl,
    CppWhereStmt,
    CppWhile,
)
from alforce.hir.source_model import (  # noqa: E402
    SOURCE_CONSTRUCT_BODY_FIELDS,
    SourceSyntaxClass,
    iter_source_nested_stmt_ids,
)
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _int_var(name: str) -> CppVarDecl:
    return CppVarDecl(name=name, type=CppFundamentalType("int", 4))


# ── the CppIR walker (body_has_goto_to) ──────────────────────────────────

def test_goto_in_a_where_body_is_seen():
    """The audit's F-6 reproduction, at the unit level."""
    assert body_has_goto_to(
        [CppWhereStmt(body=[CppGoto(label=30)], elsewhere=[])],
        30,
    ) is True


def test_goto_in_an_elsewhere_branch_is_seen():
    assert body_has_goto_to(
        [CppWhereStmt(body=[], elsewhere=[CppElsewhere(body=[CppGoto(label=31)])])],
        31,
    ) is True


def test_goto_in_a_forall_is_seen():
    assert body_has_goto_to([CppForallStmt(body=[CppGoto(label=32)])], 32) is True


def test_goto_in_a_lambda_is_seen():
    assert body_has_goto_to([CppLambda(body=[CppGoto(label=33)])], 33) is True


def test_the_scanner_still_sees_the_shapes_it_always_did():
    assert body_has_goto_to([CppGoto(label=1)], 1) is True
    assert body_has_goto_to([CppCompound(stmts=[CppGoto(label=2)])], 2) is True
    assert body_has_goto_to([CppFor(body=[CppGoto(label=3)])], 3) is True
    assert body_has_goto_to([CppWhile(body=[CppGoto(label=4)])], 4) is True
    assert body_has_goto_to([CppIf(then_body=[], else_body=[CppGoto(label=5)])], 5) is True


def test_the_scanner_does_not_invent_a_goto():
    assert body_has_goto_to(
        [CppWhereStmt(body=[_int_var("x")], elsewhere=[])],
        99,
    ) is False
    assert body_has_goto_to([_int_var("y")], 99) is False


# ── Path A SourceProgram walker & lowering ───────────────────────────────

def _nested_goto_targets(src_text: str, tmp_path: Path, fname: str) -> set[int]:
    p = tmp_path / fname
    p.write_text(src_text, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    node_map = {n.node_id: n for n in prog.nodes}
    targets: set[int] = set()

    def _walk_item(item) -> None:
        for nid in iter_source_nested_stmt_ids(item, node_map.get):
            nd = node_map[nid]
            if nd.syntax_class is SourceSyntaxClass.GOTO:
                for gfld in nd.fields:
                    if gfld.field_key == ("target_label",) and gfld.items:
                        val = getattr(gfld.items[0], "value", None)
                        if isinstance(val, int):
                            targets.add(val)
            tag = str(nd.node_id.structural_path[1]) if len(nd.node_id.structural_path) > 1 else ""
            if tag == "WhereConstruct":
                for fname_w in SOURCE_CONSTRUCT_BODY_FIELDS[tag]:
                    for wf in nd.fields:
                        if wf.field_key == (fname_w,):
                            for witem in wf.items:
                                _walk_item(witem)

    for root_item in prog.files[0].root_items:
        unit = node_map[root_item.node_id]
        for fld in unit.fields:
            if fld.field_key == ("body",):
                for body_item in fld.items:
                    _walk_item(body_item)
    return targets


def _lower_cpp(src_text: str, tmp_path: Path, fname: str) -> str:
    p = tmp_path / fname
    p.write_text(src_text, encoding="utf-8")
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
    return ctx._emitted[str(p)]["cpp"]


def test_select_case_default_goto_target_is_collected(tmp_path: Path):
    """A GOTO inside CASE DEFAULT is walked via SOURCE_CONSTRUCT_BODY_FIELDS and lowered with its label."""
    assert "default_body" in SOURCE_CONSTRUCT_BODY_FIELDS["SelectCase"]
    src = """\
program p
  implicit none
  integer :: i, k
  k = 2
  do 30 i = 1, 3
    select case (i)
    case (1)
      k = k + 1
    case default
      goto 30
    end select
    k = k + 10
30 continue
  print *, k
end program p
"""
    assert 30 in _nested_goto_targets(src, tmp_path, "sel_goto.f90")
    cpp = _lower_cpp(src, tmp_path, "sel_goto_l.f90")
    assert "goto label_30;" in cpp
    assert "label_30:" in cpp


def test_where_elsewhere_goto_target_is_collected(tmp_path: Path):
    """A GOTO inside WHERE/ELSEWHERE is walked via iter_source_nested_stmt_ids."""
    assert "elsewhere_body" in SOURCE_CONSTRUCT_BODY_FIELDS["WhereConstruct"]
    src = """\
program p
  implicit none
  integer :: a(3), b(3), i
  a = (/ 1, -2, 3 /)
  b = 0
  do 31 i = 1, 2
    where (a > 0)
      b = 1
    elsewhere (a <= 0)
      goto 31
    end where
    b = 2
31 continue
  print *, b
end program p
"""
    assert 31 in _nested_goto_targets(src, tmp_path, "where_goto.f90")
    cpp = _lower_cpp(src, tmp_path, "where_goto_l.f90")
    assert "goto label_31;" in cpp
    assert "label_31:" in cpp


def test_the_targets_that_always_worked_still_are(tmp_path: Path):
    """Controls: plain GOTO, IF/ELSEIF/ELSE, WHERE body, and CASE branch."""
    src = """\
subroutine s(n)
  implicit none
  integer :: n, a(2), b(2)
  a = 1
  if (n < 0) then
    goto 1
  elseif (n == 0) then
    goto 2
  else
    select case (n)
    case (1)
      goto 3
    end select
  end if
  where (a > 0)
    b = 1
  elsewhere
    b = 2
  end where
1 continue
2 continue
3 continue
end subroutine s
"""
    targets = _nested_goto_targets(src, tmp_path, "ctrl_goto.f90")
    assert {1, 2, 3} <= targets
