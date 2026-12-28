"""P0-3B: Guarded missing USE, ONLY must not contaminate unrelated undeclared names.

Provenance:
  - Audit of ``CollectionValidationPass`` (``collection_validation.py:141``):
    ``_scope_has_guarded_missing_use(ref.scope_id)`` returns ``True`` whenever
    an enclosing scope has *any* guarded missing ``USE``, regardless of guard
    implication or ``ONLY:`` import lists.  Consequently, an unrelated
    undeclared name ``bogus`` under either a different guard (``OTHER_FLAG``)
    or even the same guard (``EXT_T``) is misclassified as ``INPUT_MISSING``
    instead of ``SOURCE_INVALID`` when the missing ``USE`` carries an explicit
    ``ONLY:`` clause that does not list ``bogus``.
  - Conversely, a broad missing ``USE`` without ``ONLY:`` (Wannier90
    ``#ifdef USE_MPI08; use mpi_f08`` + ``#ifdef USE_MPI``) and a matching
    ``ONLY:`` local/renamed name MUST still classify as ``INPUT_MISSING``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.semantic_values import ConfigDomainStatus
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_full(tmp_path: Path, filename: str, source: str) -> tuple[dict, PassContext, object]:
    src = tmp_path / filename
    src.write_text(source, encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False,
    )
    return parsed, ctx, res


def test_guarded_missing_use_only_cross_guard_unrelated_is_source_invalid(
    tmp_path: Path,
) -> None:
    source = """\
module m_user
  implicit none
#ifdef EXT_T
  use missing_ext_mod, only: ext_t
#endif
  integer, parameter :: p = 1
contains
  subroutine bad_sub()
#ifdef OTHER_FLAG
    bogus = p
#endif
  end subroutine bad_sub
end module m_user
"""
    parsed, ctx, res = _run_full(tmp_path, "cross_guard.F90", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    bogus_recs = [
        rec for rec in ctx.bound_program.invalid_subdomains
        if "'bogus'" in rec.reason
    ]
    assert bogus_recs, ctx.bound_program.invalid_subdomains
    assert all(rec.status is ConfigDomainStatus.SOURCE_INVALID for rec in bogus_recs), bogus_recs


def test_guarded_missing_use_only_same_guard_unrelated_is_source_invalid(
    tmp_path: Path,
) -> None:
    source = """\
module m_user
  implicit none
#ifdef EXT_T
  use missing_ext_mod, only: ext_t
#endif
  integer, parameter :: p = 1
contains
  subroutine bad_sub()
#ifdef EXT_T
    bogus = p
#endif
  end subroutine bad_sub
end module m_user
"""
    parsed, ctx, res = _run_full(tmp_path, "same_guard.F90", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    bogus_recs = [
        rec for rec in ctx.bound_program.invalid_subdomains
        if "'bogus'" in rec.reason
    ]
    assert bogus_recs, ctx.bound_program.invalid_subdomains
    assert all(rec.status is ConfigDomainStatus.SOURCE_INVALID for rec in bogus_recs), bogus_recs


def test_guarded_missing_use_only_matching_rename_is_input_missing(
    tmp_path: Path,
) -> None:
    source = """\
module m_user
  implicit none
#ifdef EXT_T
  use missing_ext_mod, only: local_ext => ext_t
#endif
contains
  subroutine use_it(out_v)
    integer, intent(out) :: out_v
#ifdef EXT_T
    out_v = local_ext
#else
    out_v = 0
#endif
  end subroutine use_it
end module m_user
"""
    parsed, ctx, res = _run_full(tmp_path, "match_rename.F90", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    ext_recs = [
        rec for rec in ctx.bound_program.invalid_subdomains
        if "'local_ext'" in rec.reason
    ]
    assert ext_recs, ctx.bound_program.invalid_subdomains
    assert all(rec.status is ConfigDomainStatus.INPUT_MISSING for rec in ext_recs), ext_recs
