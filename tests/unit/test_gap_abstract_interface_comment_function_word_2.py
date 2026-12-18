"""DFTD4 mctc/ncoord/type.f90 — deferred type-bound procedure whose abstract
interface header is hidden behind a doc comment containing the word ``function``.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/ncoord/type.f90
    (``procedure(ncoord_dcount), deferred :: ncoord_dcount`` in ``ncoord_type``,
    abstract interface ``!> Derivative of the counting function w.r.t. the
    distance.`` immediately before ``elemental function ncoord_dcount(...)``,
    and ``self%ncoord_dcount(...)`` calls in the module's procedures)
  - build_dftd4/pipeline.log (full 143-file corpus with compile_commands macro
    candidates: every file fails with 0 outputs and
    ``E_UNBOUND: unknown member 'ncoord_dcount' in derived-type access``)

Observed failure:
  With an external macro candidate set (dftd4's compile_commands define e.g.
  ``-DIK=i4``), ``macro_slots`` is non-empty, so source lines are tokenized with
  ``allow_comment_coalesce=False``.  Comment lines inside ``abstract interface``
  then become separate ``SourceTextEvent`` statements split into words; the
  word ``function`` in the comment prose is taken as a procedure header by
  ``extract_interface_procs_from_source``, so the real ``function eval_dcount``
  header that follows is consumed as that bogus header's body.  The deferred
  binding ``eval_dcount`` then has no resolved interface entry and every
  ``self%eval_dcount(...)`` access is rejected as an unknown member.
"""

from __future__ import annotations

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_SOURCE = """\
module gap_iface_comment_type_mod
   implicit none
   type, abstract :: base_t
      real(8) :: scale = 1.0d0
   contains
      procedure :: twice
      procedure(eval_d), deferred :: eval_d
   end type base_t
   abstract interface
      !> Derivative of the evaluation function w.r.t. the argument.
      function eval_d(self, x) result(y)
         import :: base_t
         class(base_t), intent(in) :: self
         real(8), intent(in) :: x
         real(8) :: y
      end function eval_d
   end interface
contains
   function twice(self, x) result(y)
      class(base_t), intent(in) :: self
      real(8), intent(in) :: x
      real(8) :: y
      y = self%eval_d(x)
   end function twice
end module gap_iface_comment_type_mod
"""

_CANDIDATES = [{
    "candidate_set_id": "gap0000000000000000000000000001",
    "compiler": "gfortran",
    "operations": ["-DWITH_JSON=0"],
    "candidate_source_kind": "compile_commands",
    "candidate_source": {},
}]


def test_abstract_interface_comment_function_word_deferred_type_bound(tmp_path):
    src = tmp_path / "gap_iface_comment_type_mod.F90"
    src.write_text(_SOURCE)
    parsed = parse_file_entry(
        {
            "id": src.stem,
            "path": str(src),
            "flags": {},
            "external_macro_candidate_sets": _CANDIDATES,
        },
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    errors = [(d.code, d.message) for d in result.diagnostics.errors()]
    assert result.ok, errors
