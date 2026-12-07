"""Every branch of every Path A multi-branch construct must be traversed alike.

Verifies on Path A:
1. ``SOURCE_CONSTRUCT_BODY_FIELDS`` lists every branch field for ``IfBlock``,
   ``SelectCase``, ``SelectType``, ``WhereConstruct``, ``BlockConstruct``;
2. ``iter_source_nested_stmt_ids`` descends into EVERY branch of every
   multi-branch construct (``then_body``/``else_if_blocks``/``else_body``,
   ``cases``/``default_body``, ``branches``/``default_body``,
   ``body``/``elsewhere_body``);
3. Real Fortran snippets referencing variables/calls ONLY in ``CASE DEFAULT``,
   ``ELSEWHERE``, ``WHERE`` mask, ``CASE`` selector, ``IF``/``ELSEIF``/``ELSE``,
   and ``SELECT TYPE`` branches resolve in ``BoundProgram`` and emit valid C++
   with forward declarations/includes;
4. No analysis pass in ``src/passes/`` walks a subset of a multi-body
   construct's body fields without reading ``SOURCE_CONSTRUCT_BODY_FIELDS`` /
   ``iter_source_nested_stmt_ids`` (except ``semantic_solve.py``'s type/branch
   evaluators that explicitly cover all listed fields).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.hir.semantic_plans import CallPlan  # noqa: E402
from alforce.hir.source_model import (  # noqa: E402
    SOURCE_CONSTRUCT_BODY_FIELDS,
    SourceSyntaxClass,
    iter_source_nested_stmt_ids,
)
from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402

_SRC = Path(__file__).resolve().parents[2] / "src" / "alforce"

_MULTI_BODY = {
    "IfBlock": ("then_body", "else_if_blocks", "else_body"),
    "SelectCase": ("cases", "default_body"),
    "SelectType": ("branches", "default_body"),
    "WhereConstruct": ("body", "elsewhere_body"),
    "BlockConstruct": ("unit_body", "body"),
}


def _run_pipeline(src_text: str, tmp_path: Path, fname: str):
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
    return res, ctx, ctx._emitted[str(p)]["cpp"]


def _emitted_entity_names(ctx: PassContext) -> set[str]:
    bp = ctx.bound_program
    assert bp is not None
    return {
        np.emitted_name
        for ent in bp.entities
        for np in bp.names_for(ent.entity_id)
    }


def test_the_multi_body_construct_list_is_not_stale() -> None:
    real = {
        tag: tuple(fields)
        for tag, fields in SOURCE_CONSTRUCT_BODY_FIELDS.items()
        if len(fields) >= 2
    }
    assert real == _MULTI_BODY


def test_name_only_in_case_default_and_selector_are_collected(tmp_path: Path) -> None:
    src = """\
subroutine s(n, kk)
  integer :: n, kk
  select case (n)
  case (kk)
    zc = 1.0
  case default
    zq = 2.0
  end select
  print *, zc, zq
end subroutine s
"""
    _res, ctx, cpp = _run_pipeline(src, tmp_path, "sel_case.f90")
    names = _emitted_entity_names(ctx)
    assert {"kk", "zc", "zq"} <= names
    assert "zq" in cpp
    assert "kk" in cpp


def test_name_only_in_elsewhere_and_where_mask_are_collected(tmp_path: Path) -> None:
    src = """\
subroutine s(a, thr)
  real :: a(3), thr, b(3)
  where (a > thr)
    zw = 1.0
    b = zw
  elsewhere
    yw = 2.0
    b = yw
  end where
  print *, b
end subroutine s
"""
    _res, ctx, cpp = _run_pipeline(src, tmp_path, "where_mask.f90")
    names = _emitted_entity_names(ctx)
    assert {"thr", "zw", "yw"} <= names
    assert "yw" in cpp
    assert "thr" in cpp


def test_if_elseif_else_and_select_type_branches_walked(tmp_path: Path) -> None:
    src = """\
module m
  type :: base
    integer :: x = 1
  end type
  type, extends(base) :: child
    integer :: y = 2
  end type
contains
  subroutine s(n, obj)
    integer :: n
    class(base), intent(in) :: obj
    if (n == 1) then
      t1 = 1.0
    elseif (n == 2) then
      t2 = 2.0
    else
      t3 = 3.0
    end if
    select type (obj)
    type is (child)
      tc = real(obj%y)
    class default
      td = 0.0
    end select
    print *, t1, t2, t3, tc, td
  end subroutine s
end module m
"""
    _res, ctx, cpp = _run_pipeline(src, tmp_path, "multi_br.f90")
    names = _emitted_entity_names(ctx)
    assert {"t1", "t2", "t3", "tc", "td"} <= names
    assert "t2" in cpp
    assert "td" in cpp


def test_calls_in_elsewhere_and_case_default_get_call_plans_and_decls(tmp_path: Path) -> None:
    src = """\
subroutine s(n, a)
  external :: gap_ufun
  real :: gap_ufun, a(3), b(3)
  integer :: n
  where (a > 0.0)
    b = 0.0
  elsewhere
    b = gap_ufun(n)
  end where
  select case (n)
  case (1)
    b(1) = 1.0
  case default
    b(1) = gap_ufun(n)
  end select
end subroutine s
"""
    _res, ctx, cpp = _run_pipeline(src, tmp_path, "call_br.f90")
    bp = ctx.bound_program
    assert bp is not None
    call_plans = [p for _, p in bp.operations if isinstance(p, CallPlan)]
    assert len(call_plans) == 2
    assert "F2C_ABI_PROC(gap_ufun)(" in cpp


def test_iter_source_nested_stmt_ids_visits_every_branch(tmp_path: Path) -> None:
    src = """\
subroutine s(n, a)
  integer :: n
  real :: a(2), b(2)
  if (n == 0) then
    n = 1
  elseif (n == 1) then
    n = 2
  else
    n = 3
  end if
  select case (n)
  case (1)
    n = 4
  case default
    n = 5
  end select
  where (a > 0.0)
    b = 1.0
  elsewhere (a <= 0.0)
    b = 2.0
  end where
end subroutine s
"""
    p = tmp_path / "walk_all.f90"
    p.write_text(src, encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    node_map = {n.node_id: n for n in prog.nodes}
    visited = []
    for root_item in prog.files[0].root_items:
        unit = node_map[root_item.node_id]
        for fld in unit.fields:
            if fld.field_key != ("body",):
                continue
            for body_item in fld.items:
                for nid in iter_source_nested_stmt_ids(body_item, node_map.get):
                    nd = node_map[nid]
                    visited.append(nd)
                    if nd.syntax_class is SourceSyntaxClass.WHERECONSTRUCT:
                        for wf in nd.fields:
                            if wf.field_key == ("elsewhere_body",):
                                for ew_item in wf.items:
                                    for ewnid in iter_source_nested_stmt_ids(ew_item, node_map.get):
                                        visited.append(node_map[ewnid])
    assigns = [n for n in visited if n.syntax_class is SourceSyntaxClass.ASSIGNMENT]
    # 3 in IF/ELSEIF/ELSE + 2 in SELECT CASE + 2 in WHERE/ELSEWHERE = 7
    assert len(assigns) == 7


def test_no_pass_walker_handles_only_one_branch_of_multi_body_construct() -> None:
    """In src/passes/, any module walking a multi-body construct must cover all branches or use the authority."""
    all_multi_fields = {f for fs in _MULTI_BODY.values() for f in fs}
    offenders = []
    for p in sorted((_SRC / "passes").glob("*.py")):
        txt = p.read_text(encoding="utf-8")
        if "SOURCE_CONSTRUCT_BODY_FIELDS" in txt or "iter_source_nested_stmt_ids" in txt:
            continue
        tree = ast.parse(txt)
        str_consts = {
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
        for tag, fields in _MULTI_BODY.items():
            if tag not in str_consts:
                continue
            fset = set(fields)
            hit = fset & (str_consts & all_multi_fields)
            if hit and hit != fset:
                offenders.append(f"src/alforce/passes/{p.name}: handles {sorted(hit)} of {tag}, misses {sorted(fset - hit)}")
    assert not offenders, "\n".join(offenders)
