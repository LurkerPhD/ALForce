"""Native/external module derivation in Path A must adopt the session's compile flags."""

from __future__ import annotations

from pathlib import Path
import pytest

from src.hir.semantic_values import DefaultKind, ExplicitKind, IntegerLiteral, IntrinsicCategory, IntrinsicTypeExpr
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

_MOD_SOURCE = """\
module m_w
  implicit none
  integer :: icount = 7
  real :: rval = 1.0
  real(8) :: dval = 1.0d0
  integer(4) :: ival = 7
end module m_w
"""

_CONSUMER_SOURCE = """\
subroutine check_w()
  use m_w
  implicit none
  print *, icount, rval, dval, ival
end subroutine check_w
"""

_EXPECTED = {
    (4, 4): {
        "icount": ("f2c_i4", 4),
        "rval": ("f2c_r4", 4),
        "dval": ("f2c_r8", 8),
        "ival": ("f2c_i4", 4),
    },
    (8, 8): {
        "icount": ("f2c_i8", 8),
        "rval": ("f2c_r8", 8),
        "dval": ("f2c_r8", 8),
        "ival": ("f2c_i4", 4),
    },
}


def _run_pipeline(paths: list[Path], int_width: int, real_width: int) -> PassContext:
    parsed_files = []
    for p in paths:
        pre = _build_preproc_file_record(
            {"id": p.stem, "path": str(p), "flags": {"int_width": int_width, "real_width": real_width}},
            [str(p.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": int_width,
        "real_width": real_width,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    return ctx


def _extract_module_var_widths(ctx: PassContext, mod_name: str, int_width: int, real_width: int) -> dict[str, tuple[str, int]]:
    bp = ctx.bound_program
    assert bp is not None
    out: dict[str, tuple[str, int]] = {}
    for ent in bp.entities:
        if not ent.declarations:
            continue
        names = [
            np for np in bp.names_for(ent.entity_id)
            if np.module_name.lower() == mod_name.lower()
        ]
        if not names:
            continue
        texpr = ent.declarations[0].type.cases[0].value
        if not isinstance(texpr, IntrinsicTypeExpr):
            continue
        if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
            w = texpr.kind.expression.value
        elif isinstance(texpr.kind, DefaultKind):
            w = real_width if texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX) else int_width
        else:
            continue
        prefix = "f2c_r" if texpr.category is IntrinsicCategory.REAL else "f2c_i"
        out[names[0].emitted_name.lower()] = (f"{prefix}{w}", w)
    return out


@pytest.mark.parametrize("int_width,real_width", [(4, 4), (8, 8)])
def test_native_module_widths_follow_the_session_config(
    tmp_path: Path, int_width: int, real_width: int,
) -> None:
    """An external module discovered via USE must adopt the session's ``-i8``/``-r8`` flags."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "m_w.f90").write_text(_MOD_SOURCE, encoding="utf-8")
    consumer = proj / "consumer.f90"
    consumer.write_text(_CONSUMER_SOURCE, encoding="utf-8")

    # Pass ONLY consumer.f90 so m_w.f90 is discovered as an external module.
    ctx = _run_pipeline([consumer], int_width, real_width)
    got = _extract_module_var_widths(ctx, "m_w", int_width, real_width)
    assert got == _EXPECTED[(int_width, real_width)]


def test_native_module_widths_agree_across_the_two_entry_points(tmp_path: Path) -> None:
    """Direct conversion of ``m_w.f90`` and external discovery via ``consumer.f90`` agree."""
    proj = tmp_path / "proj"
    proj.mkdir()
    mod_p = proj / "m_w.f90"
    mod_p.write_text(_MOD_SOURCE, encoding="utf-8")
    cons_p = proj / "consumer.f90"
    cons_p.write_text(_CONSUMER_SOURCE, encoding="utf-8")

    for int_width, real_width in ((4, 4), (8, 8)):
        direct_ctx = _run_pipeline([mod_p, cons_p], int_width, real_width)
        ext_ctx = _run_pipeline([cons_p], int_width, real_width)
        assert (
            _extract_module_var_widths(direct_ctx, "m_w", int_width, real_width)
            == _extract_module_var_widths(ext_ctx, "m_w", int_width, real_width)
        )


def test_a_subroutine_name_does_not_claim_a_module_name(tmp_path: Path) -> None:
    """Only MODULE units enter external module discovery, never a SUBROUTINE of the same name."""
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "aaa.f90").write_text(
        "subroutine shared_mod()\n  implicit none\nend subroutine shared_mod\n",
        encoding="utf-8",
    )
    (proj / "zzz.f90").write_text(
        "module shared_mod\n  implicit none\n  integer :: payload = 42\nend module shared_mod\n",
        encoding="utf-8",
    )
    consumer = proj / "consumer.f90"
    consumer.write_text(
        "program p\n  use shared_mod\n  implicit none\n  print *, payload\nend program p\n",
        encoding="utf-8",
    )

    ctx = _run_pipeline([consumer], 4, 4)
    got = _extract_module_var_widths(ctx, "shared_mod", 4, 4)
    assert got == {"payload": ("f2c_i4", 4)}


def test_an_unrelated_module_cannot_supply_a_derived_type(tmp_path: Path) -> None:
    """An unrelated module's array ``x`` in a sibling tree must not pollute ``b_mod``'s scalar ``x``."""
    proj = tmp_path / "proj"
    work = proj / "work"
    sib = proj / "sibling"
    work.mkdir(parents=True)
    sib.mkdir(parents=True)
    (work / "b_mod.f90").write_text(
        "module b_mod\n  implicit none\n  integer :: x = 7\nend module b_mod\n",
        encoding="utf-8",
    )
    (sib / "other_mod.f90").write_text(
        "module other_mod\n  implicit none\n  real(8) :: x(4)\nend module other_mod\n",
        encoding="utf-8",
    )
    caller = work / "caller.f90"
    caller.write_text(
        "program p\n  use b_mod\n  implicit none\n  print *, x\nend program p\n",
        encoding="utf-8",
    )

    ctx = _run_pipeline([caller], 4, 4)
    got = _extract_module_var_widths(ctx, "b_mod", 4, 4)
    assert got == {"x": ("f2c_i4", 4)}
    bp = ctx.bound_program
    assert bp is not None
    for ent in bp.entities:
        if any(np.emitted_name.lower() == "x" and np.module_name.lower() == "b_mod" for np in bp.names_for(ent.entity_id)):
            assert ent.declarations[0].shape.cases[0].value.__class__.__name__ == "NoShape"
