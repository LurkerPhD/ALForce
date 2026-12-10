"""A macro name that appears only inside a comment is not a macro use.

Production cycle: stem ``c/bobyqa_c`` (corpus 023-prima) reported
"no output from pipeline".  The stem itself parses; its ``.cpp`` was never
emitted because every provider it USEs failed preprocessing:

  * ``fortran/bobyqa/bobyqa.f90`` line 62 is a Fortran ``!`` comment
    ("! setting PRIMA_REAL_PRECISION and PRIMA_INTEGER_KIND ...").
  * ``fortran/common/ppf.h`` lines 14/15/39/107/108 are C block-comment
    text ("* PRIMA_INTEGER_KIND  the integer kind ...").

Both files run under a compile database that declares candidate macros
(``-DPRIMA_INTEGER_KIND=0 -DPRIMA_REAL_PRECISION=64``).  The macro rescan
lexes comment text as ordinary tokens once a macro environment exists and
reports ``SOURCE_MACRO_CANDIDATES_INCOMPLETE`` for each comment word that
happens to name a candidate macro.  ``step3_parse`` turns ANY DAG diagnostic
into ``status: error``, so the file produces no ``.cpp``; every ``USE``r of
``consts_mod`` / ``bobyqa_mod`` / ``infnan_mod`` / ``memory_mod`` is then
refused with ``[R3] unresolved module`` — which is what killed ``bobyqa_c``.

Semantic authority: comments are removed before macro expansion (C11
6.4/3 translation phase 3 precedes phase 4; F2018 6.3.2.2 — a ``!`` comment
is not part of the statement).  Comment text therefore cannot create a
macro requirement.

The positive control (a macro name used in CODE must still be refused) is
part of the case: without it, a blanket suppression of the diagnostic would
also pass, and "the unknown macro could change this statement" is exactly
the fact that diagnostic exists to report.
"""

from __future__ import annotations

from pathlib import Path

from alforce.steps.step2_preproc import _build_source_models

_SENTINEL = "SOURCE_MACRO_CANDIDATES_INCOMPLETE"

# The shape a corpus protocol hands the preprocessor: one observed compile
# command, universe NOT declared complete (the standard case — see
# src/alforce/compile_commands.py, which always sets this False).
_CANDIDATE_RECORDS = [{
    "operations": ["-DPRIMA_REAL_PRECISION=64"],
    "candidate_source_kind": "compile_commands",
    "candidate_source_path": "protocol.json",
    "candidate_source_digest": "0" * 64,
    "candidate_universe_complete": False,
}]


def _diagnostics(path: Path, include_dirs: list[Path]) -> list[tuple[str, str]]:
    _bundle, dag, _is_free = _build_source_models(
        str(path),
        [str(d) for d in include_dirs],
        fc="gfortran",
        fixed_format=None,
        candidate_records=_CANDIDATE_RECORDS,
    )
    return [(d.code, d.message) for d in dag.diagnostics]


class TestMacroNameInCommentIsNotAMacroUse:
    def test_free_form_bang_comment_naming_a_candidate_macro(self, tmp_path: Path) -> None:
        """fortran/bobyqa/bobyqa.f90:62 — a ``!`` comment names PRIMA_* macros."""
        source = tmp_path / "provider.f90"
        source.write_text(
            "module provider_mod\n"
            "implicit none\n"
            "! setting PRIMA_REAL_PRECISION and PRIMA_INTEGER_KIND in common/ppf.h\n"
            "integer :: n\n"
            "end module provider_mod\n",
            encoding="utf-8")
        diags = _diagnostics(source, [])
        assert not diags, f"comment text demanded macro knowledge: {diags}"

    def test_included_header_block_comment_naming_a_candidate_macro(
            self, tmp_path: Path) -> None:
        """fortran/common/ppf.h:14 — an include'd header's ``/* */`` comment."""
        (tmp_path / "ppf.h").write_text(
            "/*\n"
            " * PRIMA_REAL_PRECISION selects the working real kind.\n"
            " */\n",
            encoding="utf-8")
        source = tmp_path / "consumer.F90"
        source.write_text(
            '#include "ppf.h"\n'
            "module consumer_mod\n"
            "integer, parameter :: rp = 8\n"
            "end module consumer_mod\n",
            encoding="utf-8")
        diags = _diagnostics(source, [tmp_path])
        assert not diags, f"header comment text demanded macro knowledge: {diags}"

    def test_code_use_of_the_same_macro_is_still_refused(self, tmp_path: Path) -> None:
        """Positive control: an expression use is a real macro invocation."""
        source = tmp_path / "user.f90"
        source.write_text(
            "module user_mod\n"
            "implicit none\n"
            "integer :: n\n"
            "n = PRIMA_REAL_PRECISION\n"
            "end module user_mod\n",
            encoding="utf-8")
        diags = _diagnostics(source, [])
        assert any(code == _SENTINEL for code, _message in diags), (
            "a macro name in code position must still be reported as an "
            f"incomplete-candidate use; got {diags}")
