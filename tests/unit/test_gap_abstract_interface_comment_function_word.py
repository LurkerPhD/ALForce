"""DFTD4 mctc/ncoord/type.f90 — deferred binding hidden behind an abstract-interface comment.

Provenance:
  - benchmark/027-dftd4/dftd4/build/_deps/mctc-lib-src/src/mctc/ncoord/type.f90
    (``procedure(ncoord_dcount), deferred :: ncoord_dcount`` in ``ncoord_type``,
    and ``self%ncoord_dcount(...)`` calls in the module's procedures)
  - benchmark/027-dftd4/dftd4/app/argument.f90 (the edd-loop stem whose
    reconvert regenerates the full 143-file corpus; every file aborted with
    ``E_UNBOUND: unknown member 'ncoord_dcount' in derived-type access``)

Observed failure:
  With an external macro candidate set from compile_commands (for dftd4,
  ``-DWITH_JSON=0``), ``macro_slots`` is non-empty, so source lines are
  tokenized with ``allow_comment_coalesce=False``.  Comment lines inside
  ``abstract interface`` then become separate ``SourceTextEvent`` statements
  whose tokens are split into words (``!> Derivative of the evaluation
  function w.r.t. the argument.``).  ``extract_interface_procs_from_source``
  scans the tokens of each statement looking for ``FUNCTION`` and takes the
  word ``function`` in the comment prose as a procedure header (naming a
  bogus procedure after the next word), which consumes the real
  ``function ncoord_dcount(...)`` header that follows.  The deferred binding
  therefore resolves to an interface entry with empty return type and missing
  dummy declarations, and every ``self%ncoord_dcount(...)`` access is rejected
  as an unknown member.
"""

from __future__ import annotations

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_SOURCE = """\
module gap_abstract_mod
   implicit none
   type, abstract :: base_t
      real(8) :: scale = 1.0d0
   contains
      procedure :: twice
      procedure(eval_i), deferred :: eval
      procedure(eval_d), deferred :: eval_d
   end type base_t
   abstract interface
      !> Abstract evaluation function
      function eval_i(self, x) result(y)
         import :: base_t
         class(base_t), intent(in) :: self
         real(8), intent(in) :: x
         real(8) :: y
      end function eval_i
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
      y = 2.0d0 * self%eval(x)
   end function twice
   function slope(self, x) result(y)
      class(base_t), intent(in) :: self
      real(8), intent(in) :: x
      real(8) :: y
      y = self%eval_d(x)
   end function slope
end module gap_abstract_mod
"""

_CANDIDATES = [{
    "candidate_set_id": "gap0000000000000000000000000000",
    "compiler": "gfortran",
    "operations": ["-DWITH_JSON=0"],
    "candidate_source_kind": "compile_commands",
    "candidate_source": {},
}]


def test_abstract_interface_comment_function_word(tmp_path):
    src = tmp_path / "gap_abstract_interface_comment_function_word.F90"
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
