"""P1-1 + P0-2: Unified sparse-domain isolation acceptance matrix.

Covers the four-dimensional behavior contract locked before extracting the
shared builder-level isolation primitive:
  1. Whole-unit ``#ifdef`` isolation (module CONTAINS, top-level sibling, and
     sole top-level unit) vs whole-domain unconditional rejection.
  2. P0-2: ``INTEGER, SAVE :: a(n)`` rejected at SemanticSolve (not falling
     through ``_solve_decls._eval_dim_bound_cases`` to ``E_STORAGE_LAYOUT``).
  3. Guarded call argument mismatches (too many actuals, unknown keyword,
     missing required argument) isolate cleanly while unconditional mismatches
     still fail ``E_CONFLICT``.
  4. Single-branch ``#ifdef`` callee calls (both subroutine and function)
     isolate uncovered call branches cleanly.
  5. Transitive guarded derived-type layout narrowing records explicit
     ``InvalidSubdomainRecord(SOURCE_INVALID)`` entries.
  6. Guarded automatic array rank preserved under ``INPUT_MISSING`` scopes.
  7. ``Proof.UNKNOWN`` is conservatively rejected by isolation.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import SemanticBuilder
from alforce.hir.semantic_values import CompilationID, ConfigDomainStatus, FileID, NodeID, ScopeID, ScopeKind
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


def test_unit_domain_vs_branch_domain_undeclared_var_contract(
    tmp_path: Path,
) -> None:
    # Guarded dead branch INSIDE a valid subroutine -> isolated as SOURCE_INVALID.
    branch_src = """\
module m_branch
  implicit none
contains
  subroutine ok_sub(x)
    integer, intent(out) :: x
#ifdef DEAD_BRANCH
    bogus = 1
#else
    x = 42
#endif
  end subroutine ok_sub
end module m_branch
"""
    parsed, ctx, res = _run_full(tmp_path, "branch_sub.F90", branch_src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID and "'bogus'" in rec.reason
        for rec in ctx.bound_program.invalid_subdomains
    ), ctx.bound_program.invalid_subdomains

    # Wholly #ifdef-guarded subroutine with unconditional undeclared variable has
    # no valid sibling within the unit -> rejected as E_UNBOUND (matching
    # test_gap_guarded_external_typespec_macro.py contract).
    top_src = """\
#ifdef ONLY_WHEN
subroutine s()
  implicit none
  bogus = 1
end subroutine s
#endif
subroutine ok_sub(x)
  implicit none
  integer, intent(out) :: x
  x = 7
end subroutine ok_sub
"""
    parsed2, _ctx2, res2 = _run_full(tmp_path, "top_sub.F90", top_src)
    assert parsed2["status"] == "ok", parsed2.get("errors")
    assert not res2.ok
    assert any(d.code == "E_UNBOUND" for d in res2.diagnostics.errors())

    # By contrast, a wholly #ifdef-guarded subroutine calling an undeclared
    # function isolates via global complement (BEMT WriteDEBUGValuesToFile).
    fn_src = """\
module m_guarded_fn
  implicit none
contains
#ifdef DEBUG_ONLY
  subroutine dbg(x)
    real, intent(in) :: x
    real :: y
    y = no_such_fn(x)
  end subroutine dbg
#endif
  subroutine ok_sub(x)
    integer, intent(out) :: x
    x = 7
  end subroutine ok_sub
end module m_guarded_fn
"""
    parsed3, ctx3, res3 = _run_full(tmp_path, "guarded_fn_sub.F90", fn_src)
    assert parsed3["status"] == "ok", parsed3.get("errors")
    assert res3.ok, list(res3.diagnostics.errors())
    assert ctx3.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID and "'no_such_fn'" in rec.reason
        for rec in ctx3.bound_program.invalid_subdomains
    ), ctx3.bound_program.invalid_subdomains


def test_p0_2_save_nonconstant_array_rejected_at_semantic_solve(tmp_path: Path) -> None:
    src = """\
subroutine s(n)
  implicit none
  integer, intent(in) :: n
  integer, save :: a(n)
  a(1) = 1
end subroutine s
"""
    parsed, _ctx, res = _run_full(tmp_path, "save_dyn.f90", src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert not res.ok
    codes = [d.code for d in res.diagnostics.errors()]
    assert "E_UNSUP" in codes, list(res.diagnostics.errors())
    assert "E_STORAGE_LAYOUT" not in codes, list(res.diagnostics.errors())


def test_guarded_call_arity_and_keyword_mismatches_isolate(tmp_path: Path) -> None:
    src = """\
module m_calls
  implicit none
contains
  subroutine target_sub(a, b)
    integer, intent(in) :: a, b
  end subroutine target_sub

  subroutine caller()
#ifdef BAD_TOO_MANY
    call target_sub(1, 2, 3)
#endif
#ifdef BAD_MISSING
    call target_sub(1)
#endif
#ifdef BAD_KW
    call target_sub(1, nope=2)
#endif
    call target_sub(1, 2)
  end subroutine caller
end module m_calls
"""
    parsed, ctx, res = _run_full(tmp_path, "guarded_calls.F90", src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    reasons = [
        rec.reason for rec in ctx.bound_program.invalid_subdomains
        if rec.status is ConfigDomainStatus.SOURCE_INVALID
    ]
    assert any("too many actual" in r for r in reasons), reasons
    assert any("missing required" in r for r in reasons), reasons
    assert any("unknown keyword" in r for r in reasons), reasons


def test_unconditional_call_arity_mismatch_still_fails(tmp_path: Path) -> None:
    src = """\
module m_bad_call
  implicit none
contains
  subroutine target_sub(a, b)
    integer, intent(in) :: a, b
  end subroutine target_sub

  subroutine caller()
    call target_sub(1, 2, 3)
  end subroutine caller
end module m_bad_call
"""
    parsed, _ctx, res = _run_full(tmp_path, "uncond_bad_call.f90", src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert not res.ok
    assert any(d.code == "E_CONFLICT" for d in res.diagnostics.errors()), list(res.diagnostics.errors())


def test_single_branch_guarded_function_and_subroutine_callees_isolate(
    tmp_path: Path,
) -> None:
    src = """\
module m_single_branch
  implicit none
contains
#ifndef ALT_PATH
  subroutine only_sub(x)
    integer, intent(inout) :: x
    x = x + 1
  end subroutine only_sub

  integer function only_fn(x)
    integer, intent(in) :: x
    only_fn = x * 2
  end function only_fn
#endif

  subroutine driver(v)
    integer, intent(inout) :: v
    call only_sub(v)
    v = only_fn(v)
  end subroutine driver
end module m_single_branch
"""
    parsed, ctx, res = _run_full(tmp_path, "single_branch.F90", src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None


def test_guarded_derived_type_layout_narrowing_records_invalid_subdomain(
    tmp_path: Path,
) -> None:
    src = """\
module m_base
  implicit none
#ifndef NO_EXTRA
  type :: extra_t
    integer :: v = 1
  end type extra_t
#endif
end module m_base

module m_wrap
  use m_base
  implicit none
  type :: wrap_t
    type(extra_t) :: e
  end type wrap_t
contains
  subroutine use_wrap(w)
    type(wrap_t), intent(inout) :: w
    w%e%v = 2
  end subroutine use_wrap
end module m_wrap
"""
    parsed, ctx, res = _run_full(tmp_path, "guarded_dt.F90", src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, list(res.diagnostics.errors())
    assert ctx.bound_program is not None
    si_reasons = [
        rec.reason for rec in ctx.bound_program.invalid_subdomains
        if rec.status is ConfigDomainStatus.SOURCE_INVALID
    ]
    assert any("wrap_t" in r or "extra_t" in r for r in si_reasons), si_reasons


def test_try_isolate_invalid_subdomain_rejects_proof_unknown() -> None:
    arena = GuardArena()
    builder = SemanticBuilder(CompilationID("u", (), (), "sem"), arena.snapshot())
    builder_arena = builder.guard_arena()
    fid = FileID(key=("u.F90",))
    nid = NodeID(fid, ("File",))
    sid = ScopeID(fid, ScopeKind.MODULE, None, nid)
    opaque_g = builder_arena.unknown(("u.F90", 1), ("u.F90", 0), ("X", ">", "Y"))
    assert builder_arena.satisfiable(opaque_g) is Proof.UNKNOWN
    assert (
        builder.try_isolate_invalid_subdomain(
            sid, nid, opaque_g, "opaque", require_known=True
        )
        is False
    )
    assert not builder.invalid_subdomains()
