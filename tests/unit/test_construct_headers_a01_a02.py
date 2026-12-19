"""Regression tests for A01+A02: typed AST/HIR construct headers without _parse_toks_to_cpp."""

from __future__ import annotations

from pathlib import Path

from alforce.hir.semantic_values import ReferenceID
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

REPO_ROOT = Path(__file__).resolve().parents[2]


def _compile_sources(tmp_path: Path, sources: list[tuple[str, str]]) -> tuple[PassContext, dict[str, str]]:
    parsed_files = []
    paths: list[Path] = []
    for fname, code in sources:
        p = tmp_path / fname
        p.write_text(code, encoding="utf-8")
        paths.append(p)
        parsed = parse_file_entry(
            {"id": p.stem, "path": str(p), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp_by_name = {p.name: ctx._emitted[str(p)]["cpp"] for p in paths}
    return ctx, cpp_by_name


def test_construct_headers_precedence_parity(tmp_path: Path) -> None:
    code = """\
program p
  implicit none
  integer :: i, j, a(4, 3), w(4)
  logical :: m1(4), m2(4)
  a = 0
  w = (/ -1, 0, 1, 2 /)
  m1 = .false.
  m2 = .true.
  do concurrent (integer :: i = 1:4:2, j = 1:3, -2**2 < i .and. (.not. i == 1))
    a(i, j) = i + j
  end do
  forall (integer :: i = 1:4:2, j = 1:3, -2**2 < i)
    a(i, j) = a(i, j) + 1
  end forall
  where (m1)
    w = 1
  elsewhere (.not. w == 1)
    w = 2
  end where
end program p
"""
    _, cpp_by_name = _compile_sources(tmp_path, [("prog.f90", code)])
    cpp = cpp_by_name["prog.f90"]
    assert "(-2) * (-2)" not in cpp
    assert "pow((-2)" not in cpp
    assert "!(i == 1)" in cpp or "!((i == 1))" in cpp
    assert "(-i) == 1" not in cpp
    assert "(!i) == 1" not in cpp


def test_construct_headers_type_spec_and_multi_control(tmp_path: Path) -> None:
    code = """\
subroutine s(a, n)
  implicit none
  integer, intent(inout) :: a(4, 3)
  integer, intent(in) :: n
  forall (integer :: i = 1:n:2, j = 1:3, -2**2 < i)
    a(i, j) = i * 10 + j
  end forall
  do concurrent (integer :: i = 1:n:2, j = 1:3, .not. i == 1)
    a(i, j) = a(i, j) + 2
  end do
end subroutine s
"""
    _, cpp_by_name = _compile_sources(tmp_path, [("multi.f90", code)])
    cpp = cpp_by_name["multi.f90"]
    assert "+= 2" in cpp
    assert cpp.count("i = 1; i <= n; i += 2") == 2
    assert "j = 1; j <= 3; ++j" in cpp
    assert "if (!" in cpp


def test_do_concurrent_lexical_scope_isolation(tmp_path: Path) -> None:
    mod_a = "module mod_a\n  implicit none\n  integer :: arr(4) = 1\nend module mod_a\n"
    mod_b = "module mod_b\n  implicit none\n  integer :: arr(4) = 2\nend module mod_b\n"
    use_b = """\
subroutine sub(n, outv)
  use mod_b, only: arr
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: outv(4)
  integer :: i
  do concurrent (i = 1:n, arr(i) > 0)
    outv(i) = arr(i)
  end do
end subroutine sub
"""
    dir_ab = tmp_path / "ab"
    dir_ba = tmp_path / "ba"
    dir_ab.mkdir()
    dir_ba.mkdir()
    ctx_ab, cpp_ab = _compile_sources(
        dir_ab,
        [("mod_a.f90", mod_a), ("mod_b.f90", mod_b), ("use_b.f90", use_b)],
    )
    ctx_ba, cpp_ba = _compile_sources(
        dir_ba,
        [("mod_b.f90", mod_b), ("mod_a.f90", mod_a), ("use_b.f90", use_b)],
    )
    bp_ab = ctx_ab.bound_program
    bp_ba = ctx_ba.bound_program
    assert bp_ab is not None and bp_ba is not None

    def _arr_targets(bp):
        out = set()
        for rid_rec in bp.references:
            if isinstance(rid_rec, tuple) and len(rid_rec) == 2:
                rid, rinfo = rid_rec
            else:
                rid = rid_rec
                rinfo = bp.reference(rid)
            if not isinstance(rid, ReferenceID):
                continue
            for c in rinfo.targets.cases:
                np = bp.single_name_for(c.value)
                if np.emitted_name.lower() == "arr":
                    out.add((np.module_name, np.emitted_name))
        return out

    targets_ab = _arr_targets(bp_ab)
    targets_ba = _arr_targets(bp_ba)
    assert targets_ab == targets_ba == {("mod_b", "arr")}
    assert "mod_a" not in cpp_ab["use_b.f90"]
    assert "mod_a" not in cpp_ba["use_b.f90"]
    assert "mod_b" in cpp_ab["use_b.f90"]


def test_no_parse_toks_to_cpp_or_construct_token_header_in_src() -> None:
    src_root = REPO_ROOT / "src" / "alforce"
    for py_path in src_root.rglob("*.py"):
        text = py_path.read_text(encoding="utf-8")
        assert "_parse_toks_to_cpp" not in text, f"_parse_toks_to_cpp still in {py_path}"
        assert "ConstructTokenHeader" not in text, f"ConstructTokenHeader still in {py_path}"
