"""Tests for guarded missing USE detection in CollectionValidationPass.

Provenance:
  - benchmark/015-wannier90/wannier90/src/comms.F90
    (``#ifdef W90_MPI08; use mpi_f08``, ``#ifdef W90_MPI90; use mpi``,
     with overarching ``#ifdef W90_MPI`` references to ``mpi_in_place``,
     ``mpi_integer``, etc.)

Commit 5a4ff6365 changed ``_scope_has_guarded_missing_use()`` in
``CollectionValidationPass`` to check ``ur.node_id in missing_use_nodes``,
where ``missing_use_nodes`` comes only from ``builder.unsupported_constructs()``.
However, ``AssociationClosurePass`` records guarded unresolved ``USE``
statements ONLY in ``builder.invalid_subdomains()`` with
``ConfigDomainStatus.INPUT_MISSING``, never in ``unsupported_constructs()``.
As a result, ``_scope_has_guarded_missing_use()`` always returned ``False``,
causing overarching ``#ifdef W90_MPI`` references to be rejected as
``[source_invalid] unbound reference``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.semantic_values import ConfigDomainStatus
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_full_pipeline_on_source(
    tmp_path: Path, filename: str, source: str,
) -> tuple[dict, PassContext, object]:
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


def test_guarded_missing_use_isolates_overarching_guarded_refs(tmp_path: Path) -> None:
    source = """\
module m_comms
#ifdef USE_MPI08
  use nonexistent_mpi_f08
#endif
#ifdef USE_MPI90
  use nonexistent_mpi
#endif
  implicit none
contains
  subroutine sync(flag)
    integer, intent(out) :: flag
#ifdef USE_MPI
    flag = mpi_in_place + mpi_integer
#else
    flag = 1
#endif
  end subroutine sync
end module m_comms
"""
    parsed, ctx, res = _run_full_pipeline_on_source(tmp_path, "m_comms.F90", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    im_reasons = [
        rec.reason
        for rec in ctx.bound_program.invalid_subdomains
        if rec.status is ConfigDomainStatus.INPUT_MISSING
    ]
    assert any("mpi_in_place" in r for r in im_reasons), im_reasons
    assert any("mpi_integer" in r for r in im_reasons), im_reasons
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_guarded_macro_input_missing_with_resolved_use_still_rejects_unrelated_undeclared(
    tmp_path: Path,
) -> None:
    # Unconditional undeclared reference is whole-domain invalid and rejected.
    source_uncond = """\
module m_prov
  implicit none
  integer, parameter :: p = 1
end module m_prov

module m_user
  use m_prov
  implicit none
#ifdef EXT_T
  EXT_T :: val
#endif
contains
  subroutine bad_sub()
    bogus = p
  end subroutine bad_sub
end module m_user
"""
    parsed, _ctx, res = _run_full_pipeline_on_source(tmp_path, "m_user_uncond.F90", source_uncond)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert not res.ok
    errors = list(res.diagnostics.errors())
    assert any(
        d.code == "E_UNBOUND" and "'bogus'" in d.message
        for d in errors
    ), errors

    # P0-3A: Guarded unrelated undeclared reference under #ifdef OTHER_FLAG must
    # isolate as SOURCE_INVALID and never be contaminated by #ifdef EXT_T's
    # INPUT_MISSING record.
    source_guarded = """\
module m_prov2
  implicit none
  integer, parameter :: p = 1
end module m_prov2

module m_user2
  use m_prov2
  implicit none
#ifdef EXT_T
  EXT_T :: val
#endif
contains
  subroutine bad_sub()
#ifdef OTHER_FLAG
    bogus = p
#endif
  end subroutine bad_sub
end module m_user2
"""
    parsed2, ctx2, res2 = _run_full_pipeline_on_source(
        tmp_path, "m_user_guarded.F90", source_guarded
    )
    assert parsed2["status"] == "ok", parsed2.get("errors")
    assert res2.ok, list(res2.diagnostics.errors())
    assert ctx2.bound_program is not None
    bogus_recs = [
        rec for rec in ctx2.bound_program.invalid_subdomains
        if "'bogus'" in rec.reason
    ]
    assert bogus_recs, ctx2.bound_program.invalid_subdomains
    assert all(rec.status is ConfigDomainStatus.SOURCE_INVALID for rec in bogus_recs), bogus_recs
    assert any(
        rec.status is ConfigDomainStatus.INPUT_MISSING and "EXT_T" in rec.reason
        for rec in ctx2.bound_program.invalid_subdomains
    ), ctx2.bound_program.invalid_subdomains
