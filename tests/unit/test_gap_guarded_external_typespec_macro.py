"""Tests for isolating guarded external type-specifier macros as INPUT_MISSING.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (``#ifdef NF_INT1_T`` / ``NF_INT1_T value`` / ``NF_INT1_T value(MAX_NELS)``)

When an external type-specifier macro ``M`` has no candidate definitions in
compile metadata and appears inside a strictly guarded branch proving
``defined(M)`` (e.g. ``#ifdef EXT_INT1_T``):
  1. Source/macro normalization emits ``SOURCE_MACRO_CANDIDATE_INPUT_MISSING``
     with that guarded ``guard`` (for both F90 ``M :: var`` and F77 ``M var``).
  2. ``step3_parse`` does NOT abort the file when the diagnostic guard leaves
     a valid sibling domain; instead, HIR marks only the ``defined(M)``
     subdomain as ``ConfigDomainStatus.INPUT_MISSING``, allowing
     ``BoundProgram`` to seal and emit valid C++ with ``#error`` inside
     ``#ifdef M``.
  3. Negative controls: unconditional ``DECL :: value`` still fails
     ``step3_parse``, an undeclared variable inside an unrelated ``#ifdef``
     under ``IMPLICIT NONE`` still fails with ``E_UNBOUND``, and comments /
     statement keywords inside ``#ifdef M`` are not misclassified.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import ConfigDomainStatus
from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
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
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return parsed, ctx, res


def test_guarded_f77_external_typespec_macro_isolates_input_missing_subdomain(tmp_path: Path):
    source = """\
#ifdef EXT_INT1_T
      subroutine guarded_sub(out_val)
      implicit none
      integer out_val
      EXT_INT1_T value
      EXT_INT1_T arr(4)
      interface
        subroutine set_out(x)
          integer, intent(out) :: x
        end subroutine set_out
      end interface
      value = 1
      arr(1) = value
      call set_out(value)
      out_val = arr(1)
      end
#endif

      subroutine set_out(x)
      implicit none
      integer, intent(out) :: x
      x = 1
      end

      subroutine active_sub(a, b)
      implicit none
      integer a, b
      b = a * 3 + 7
      end
"""
    bundle = build_source_event_bundle(
        source,
        str(tmp_path / "guarded_f77.F"),
        lambda _name, _including: None,
        lambda _path: None,
        external_macro_candidates=(),
        external_macro_candidate_universe_complete=False,
    )
    dag = token_dag_from_source_bundle(bundle, fixed_form=True)
    arena = GuardArena.from_snapshot(dag.guard_domain)
    im_diags = [
        d for d in dag.diagnostics
        if d.code == "SOURCE_MACRO_CANDIDATE_INPUT_MISSING"
    ]
    assert im_diags, "expected guarded SOURCE_MACRO_CANDIDATE_INPUT_MISSING diagnostics"
    assert all(d.macro_name == "EXT_INT1_T" and d.guard != arena.true() for d in im_diags)

    parsed, ctx, res = _run_full_pipeline_on_source(tmp_path, "guarded_f77.F", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert res.ok, res.diagnostics.errors()
    assert ctx.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.INPUT_MISSING
        for rec in ctx.bound_program.invalid_subdomains
    )
    assert getattr(ctx, "_cpp_units", None), "expected lowered C++ translation units"


def test_unconditional_decl_macro_still_fails_step3_parse(tmp_path: Path):
    src = tmp_path / "unconditional_decl.F90"
    src.write_text("program p\nDECL :: value\nend program p\n", encoding="utf-8")
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "error"
    assert any(
        e.startswith("SOURCE_MACRO_CANDIDATE_INPUT_MISSING:")
        for e in parsed.get("errors", [])
    )


def test_undeclared_var_in_guarded_branch_still_fails_e_unbound(tmp_path: Path):
    source = """\
#ifdef SOME_FLAG
      subroutine bad_sub()
      implicit none
      bogus = 1
      end
#endif
      subroutine ok_sub(x)
      implicit none
      integer x
      x = 2
      end
"""
    parsed, _ctx, res = _run_full_pipeline_on_source(tmp_path, "undecl_guarded.F", source)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert not res.ok
    assert any(d.code == "E_UNBOUND" for d in res.diagnostics.errors())


def test_guarded_comment_or_statement_keyword_not_flagged_as_macro(tmp_path: Path):
    source = """\
#ifdef FOO_BAR
      subroutine s()
      implicit none
      integer x
      call helper(x)
      end
#endif
"""
    bundle = build_source_event_bundle(
        source,
        str(tmp_path / "kw.F"),
        lambda _name, _including: None,
        lambda _path: None,
        external_macro_candidates=(),
        external_macro_candidate_universe_complete=False,
    )
    dag = token_dag_from_source_bundle(bundle, fixed_form=True)
    assert dag.diagnostics == ()
