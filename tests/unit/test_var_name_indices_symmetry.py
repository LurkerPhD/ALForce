"""Variable names in EVERY subscript position must be collected and resolved symmetrically.

Verifies via Path A (``create_full_pipeline()``) that variables used ONLY inside:
1. derived-type component subscripts (``a%b(idx)``),
2. character array element substring indices (``f(idx2)(1:2)``),
3. array subscripts (``arr(idx3)``),
4. nested subscripts (``a%b(arr(deep))``),
are all collected into ``BoundProgram.references`` and ``AccessPlan``s (and
rejected symmetrically by ``CollectionValidationPass`` when undeclared under
``IMPLICIT NONE``).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.passes.infrastructure import PassContext  # noqa: E402
from alforce.passes.pipeline_def import create_full_pipeline  # noqa: E402
from alforce.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from alforce.steps.step3_parse import _parse_file_worker  # noqa: E402


def _run_fortran(src: str, tmp_path: Path, fname: str):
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


def _ref_target_names(ctx: PassContext) -> set[str]:
    bp = ctx.bound_program
    assert bp is not None
    out: set[str] = set()
    for _ref_id, ref in bp.references:
        for tcase in ref.targets.cases:
            for np in bp.names_for(tcase.value):
                out.add(np.emitted_name)
    return out


def test_member_access_subscript_is_collected(tmp_path: Path) -> None:
    src = """\
subroutine s(rhs)
  type :: t
    integer :: b(4)
  end type t
  type(t) :: a
  integer :: rhs
  a%b(1) = 0
  a%b(idx) = rhs
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "mem_idx.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert "idx" in _ref_target_names(ctx)
    assert "idx" in ctx._emitted[str(tmp_path / "mem_idx.f90")]["cpp"]


def test_substring_ref_indices_are_collected(tmp_path: Path) -> None:
    src = """\
subroutine s()
  character(len=4) :: f(4)
  f(idx2)(1:2) = 'ab'
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "substr_idx.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert "idx2" in _ref_target_names(ctx)
    assert "idx2" in ctx._emitted[str(tmp_path / "substr_idx.f90")]["cpp"]


def test_array_ref_subscript_still_collected(tmp_path: Path) -> None:
    src = """\
subroutine s(rhs)
  integer :: arr(4), rhs
  arr(idx3) = rhs
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "arr_idx.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert "idx3" in _ref_target_names(ctx)
    assert "idx3" in ctx._emitted[str(tmp_path / "arr_idx.f90")]["cpp"]


def test_nested_subscript_is_collected(tmp_path: Path) -> None:
    src = """\
subroutine s(rhs)
  type :: t
    integer :: b(4)
  end type t
  type(t) :: a
  integer :: arr(4), rhs
  arr = 1
  a%b(arr(deep)) = rhs
end subroutine s
"""
    res, ctx = _run_fortran(src, tmp_path, "nested_idx.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert "deep" in _ref_target_names(ctx)
    assert "deep" in ctx._emitted[str(tmp_path / "nested_idx.f90")]["cpp"]


def test_undeclared_subscripts_rejected_symmetrically_under_implicit_none(tmp_path: Path) -> None:
    for fname, stmt in (
        ("u_mem.f90", "a%b(idx) = 1"),
        ("u_sub.f90", "f(idx2)(1:2) = 'ab'"),
        ("u_arr.f90", "arr(idx3) = 1"),
    ):
        src = f"""\
subroutine s()
  implicit none
  type :: t
    integer :: b(4)
  end type t
  type(t) :: a
  integer :: arr(4)
  character(len=4) :: f(4)
  {stmt}
end subroutine s
"""
        res, _ctx = _run_fortran(src, tmp_path, fname)
        assert not res.ok
        assert any(d.code == "E_UNBOUND" for d in res.diagnostics.errors()), fname
