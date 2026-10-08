"""An OpenMP sentinelled directive is a STATEMENT, not a comment.

F2018 6.2 defines the sentinels ``!$omp`` / ``c$omp`` / ``*$omp``: the text
that follows one is a DIRECTIVE, not commentary, so reading the line as a
comment throws away a semantic requirement the source stated.  ALForce did
exactly that in two independent places — the free-format lexer's comment
branch and the fixed-format preprocessor's column-1 comment rule — and the
generated C++ therefore contained no ``#pragma omp`` at all: a loop the
source asked to be parallel ran serially, silently, and nothing failed.

These tests judge the ROOT of that — the token the lexer produces and the
line the fixed-form preprocessor keeps — plus the one mechanical translation
the C pragma requires (``parallel do`` -> ``parallel for``, and the ``end``
forms a C pragma has no use for).

The generated-code shape is judged end to end in
``tests/e2e_single/gap_omp_free_format.f90``,
``tests/e2e_single/gap_omp_continuation.f90`` and
``tests/e2e_single/gap_omp_fixed_format.f`` (their ``CHECK`` lines).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from src.lexer.lexer import (
    TokenKind, omp_directive_payload, tokenize,
)
from src.steps.step2_preproc import _join_fixed_format
from src.lowering.stmt_hir import omp_payload_to_c

ROOT = Path(__file__).resolve().parents[2]


def _omp_payloads(src: str, *, free: bool) -> list:
    """The payloads of every OMP_DIRECTIVE token in *src*."""
    return [t.value for t in tokenize(src, free_format=free)
            if t.kind == TokenKind.OMP_DIRECTIVE]


# ── the sentinel table ────────────────────────────────────────────

class TestSentinelSpelling:
    """Every sentinel the standard defines is recognised, nothing else is."""

    @pytest.mark.parametrize("line", [
        "!$omp parallel do",
        "  !$omp parallel do",          # indented free-form source
        "\t!$omp parallel do",
        "c$omp parallel",
        "*$omp parallel",
        "C$OMP PARALLEL",               # Fortran is case-insensitive
        "!$OMP$   PRIVATE(I)",          # the `$` continuation marker
    ])
    def test_a_sentinel_yields_a_payload(self, line):
        assert omp_directive_payload(line) is not None, line

    @pytest.mark.parametrize("line", [
        "! a plain comment",
        "!$ conditional compilation, not OpenMP",
        "!$ompif is not a directive spelling",   # no separator
        "     X = 1",
        "c     this is a fixed-form comment",
        "*     so is this",
    ])
    def test_a_non_sentinel_is_not_a_directive(self, line):
        assert omp_directive_payload(line) is None, line


# ── free format ───────────────────────────────────────────────────

class TestFreeFormat:
    def test_directive_is_a_token_not_a_comment(self):
        assert _omp_payloads("!$omp parallel do reduction(+:acc)\n",
                             free=True) == ["parallel do reduction(+:acc)"]

    def test_indented_directive(self):
        assert _omp_payloads("  !$omp parallel\n", free=True) == ["parallel"]

    def test_plain_comment_stays_a_comment(self):
        assert _omp_payloads("! nothing to see\n", free=True) == []

    def test_continued_directive_repeats_the_sentinel(self):
        """`!$omp ... &` + `!$omp ...` is ONE directive.

        The form the test-drive corpus uses; each physical line carries the
        sentinel, and the sentinel is not part of the payload — so a join
        that kept the second one would emit a payload the compiler cannot
        parse.
        """
        src = ("!$omp parallel do &\n"
               "!$omp if (parallel_)\n"
               "do i = 1, n\n"
               "end do\n")
        assert _omp_payloads(src, free=True) == [
            "parallel do if (parallel_)"]

    def test_dollar_continuation_marker_continues_the_previous_directive(self):
        """`!$omp$ ...` continues the previous sentinelled directive.

        This is the form the LAPACK sources use, and it does NOT need a
        trailing `&`: the `$` right after the sentinel is the marker.
        """
        src = ("!$OMP PARALLEL PRIVATE(A)\n"
               "!$OMP$ PRIVATE(B)\n"
               "      x = 1\n")
        assert _omp_payloads(src, free=True) == [
            "PARALLEL PRIVATE(A) PRIVATE(B)"]

    def test_two_independent_directives_do_not_merge(self):
        """A following sentinel with no `$`/`&` marker STARTS a directive."""
        src = ("!$omp end task\n"
               "!$omp task depend(in:x)\n"
               "      x = 1\n")
        assert _omp_payloads(src, free=True) == [
            "end task", "task depend(in:x)"]


# ── fixed format ──────────────────────────────────────────────────

class TestFixedFormat:
    def test_c_sentinel_is_not_a_comment(self):
        assert _omp_payloads("C$OMP PARALLEL\n", free=False) == ["PARALLEL"]

    def test_star_sentinel_is_not_a_comment(self):
        assert _omp_payloads("*$OMP PARALLEL\n", free=False) == ["PARALLEL"]

    def test_plain_fixed_comment_is_still_a_comment(self):
        assert _omp_payloads("C     THIS IS A COMMENT\n", free=False) == []


class TestFixedFormatPreprocessor:
    """The column-1 comment rule dropped the sentinel BEFORE the lexer ran."""

    def test_directive_line_survives_the_join(self):
        joined = _join_fixed_format(["C$OMP PARALLEL", "      I = 1"])
        assert any("C$OMP PARALLEL" in line for line in joined), joined

    def test_a_column_6_continuation_joins_onto_the_directive(self):
        joined = _join_fixed_format(["C$OMP PARALLEL PRIV", "     &ATE(I)"])
        assert any("C$OMP PARALLEL PRIVATE(I)" in line for line in joined), joined


# ── the one mechanical translation ────────────────────────────────

class TestPayloadTranslation:
    """Fortran -> C pragma payload.  Mechanical, and never a silent drop."""

    @pytest.mark.parametrize("fortran,c", [
        ("parallel do", "parallel for"),
        ("parallel do reduction(+:acc)", "parallel for reduction(+:acc)"),
        ("parallel do private(i)", "parallel for private(i)"),
        ("do", "for"),
        ("do schedule(dynamic)", "for schedule(dynamic)"),
        # A fixed-form source writes everything in upper case; the C
        # pragma is lower case and its clause names are the generated
        # code's own (lower-case) spelling of the Fortran names.
        ("PARALLEL DO PRIVATE(K) REDUCTION(+:ACC)",
         "parallel for private(k) reduction(+:acc)"),
        # Clauses after the name are carried unchanged: they are C's own
        # spelling for everything the two languages share.
        ("parallel do if (parallel_)", "parallel for if (parallel_)"),
        ("critical(testdrive_testsuite)",
         "critical(testdrive_testsuite)"),
        ("critical testdrive_testsuite", "critical testdrive_testsuite"),
        ("parallel", "parallel"),
        ("master", "master"),
        ("barrier", "barrier"),
        ("task depend(in:WORK(MYID))", "task depend(in:work(myid))"),
        ("task shared(x) depend(out:y)", "task shared(x) depend(out:y)"),
    ])
    def test_mapped_payloads(self, fortran, c):
        assert omp_payload_to_c(fortran) == (c, True)

    @pytest.mark.parametrize("fortran,c", [
        # A directive that is a NAME only, with the clause spelled as a bare
        # word rather than in parentheses.
        ("if (parallel_)", "if (parallel_)"),
    ])
    def test_a_clause_name_alone_is_emitted_but_not_mapped(self, fortran, c):
        """`if (...)` with no directive name is not a directive this table
        knows — emitted verbatim and REPORTED, never dropped."""
        assert omp_payload_to_c(fortran) == (c, False)

    @pytest.mark.parametrize("fortran", [
        "end do",
        "end parallel do",
        "end critical(name)",
        "end task",
        "end parallel",
        "end master",
    ])
    def test_end_forms_are_omitted(self, fortran):
        """C has no `omp end`: the region ends at the closing brace.

        Emitting `#pragma omp end do` would be an unknown pragma at best and
        a warning in every build; the directive is *deliberately* omitted,
        which is a mapping, not a drop.
        """
        assert omp_payload_to_c(fortran) == (None, True)

    def test_an_unrecognised_payload_is_emitted_and_flagged(self):
        """Never dropped: emitted verbatim, and reported as unmapped."""
        c, mapped = omp_payload_to_c("workshare")
        assert c == "workshare"
        assert mapped is False

    def test_clause_identifiers_go_through_the_abi_name_mangler(self):
        """The pragma names a C++ VARIABLE, so it carries the C++ spelling.

        Measured on the test-drive corpus: `reduction(+:stat)` named a
        variable the generated file declares as `stat_` (the name `stat`
        collides with the C library's own `stat`), and GCC rejected the
        pragma outright — `'int stat(const char*, stat*)' is not a variable
        in clause 'reduction'`.  The name rule has ONE authority, so the
        clause reads from it rather than from the Fortran spelling.
        """
        from src.abi.mangle import safe_ident
        assert safe_ident("stat") == "stat_"
        assert omp_payload_to_c("parallel do reduction(+:stat)") == (
            "parallel for reduction(+:stat_)", True)

    def test_openmp_clause_keywords_are_not_mangled(self):
        """`if`/`dynamic`/`to` are C++ keywords AND OpenMP vocabulary: the
        mangler must not touch them or the clause is destroyed."""
        assert omp_payload_to_c("parallel do schedule(dynamic) if (n > 0)") == (
            "parallel for schedule(dynamic) if (n > 0)", True)
        assert omp_payload_to_c("critical default(none)") == (
            "critical default(none)", True)

    def test_an_empty_payload_has_nothing_to_emit(self):
        assert omp_payload_to_c("") == (None, True)
        assert omp_payload_to_c("   ") == (None, True)


# ── emission ──────────────────────────────────────────────────────

class TestEmission:
    def _emit(self, stmt):
        from src.cpp_ir.nodes import (CppTranslationUnit, CppExternBlock,
                                      CppFunction, CppParam)
        from src.cpp_ir.cpp_types import CppFundamentalType
        from src.cpp_ir.emitter import emit_translation_unit
        void = CppFundamentalType("void", 0)
        fn = CppFunction(name="sub", return_type=void,
                         params=[CppParam(name="x", type=void,
                                          is_void_ptr=True)],
                         body=[stmt])
        tu = CppTranslationUnit(source_path="t.f", header_name="t.h")
        tu.extern_c_blocks = [CppExternBlock(functions=[fn])]
        return emit_translation_unit(tu)

    def test_pragma_is_emitted_at_column_zero(self):
        from src.cpp_ir.nodes import CppOmpDirective
        text = self._emit(CppOmpDirective(payload="parallel for"))
        assert "\n#pragma omp parallel for\n" in text

    def test_the_emitter_writes_only_the_keyword(self):
        """The C spelling is already in the payload: one translation, one place."""
        from src.cpp_ir.nodes import CppOmpDirective
        text = self._emit(CppOmpDirective(payload="critical(a) schedule(dynamic)"))
        assert "#pragma omp critical(a) schedule(dynamic)" in text

    def test_an_unmapped_payload_is_flagged_for_the_pass(self):
        """Lowering has no diagnostic channel: it RECORDS, the pass reports."""
        from src.hir.nodes import HirOmpDirective
        from src.lowering.stmt_hir import (_lower_hir_omp,
                                           unmapped_omp_directives)
        out = _lower_hir_omp(HirOmpDirective(payload="workshare"))
        assert out and out[0].payload == "workshare"
        assert unmapped_omp_directives(out) == ["workshare"]

    def test_a_mapped_payload_is_not_flagged(self):
        from src.hir.nodes import HirOmpDirective
        from src.lowering.stmt_hir import (_lower_hir_omp,
                                           unmapped_omp_directives)
        out = _lower_hir_omp(HirOmpDirective(payload="parallel do"))
        assert unmapped_omp_directives(out) == []


# ── placement: a cpp directive between the directive and its statement ──

#: LAPACK's `dsytrd_sb2st.F` writes an OpenMP region as
#:
#:     #if defined(_OPENMP)
#:     !$OMP PARALLEL ...
#:     !$OMP MASTER
#:     #endif
#:           DO 120 ...
#:
#: so a cpp directive sits between the sentinelled directive and the
#: statement it applies to.  A pending pragma must pass THROUGH the cpp
#: directive: treating `#endif` as the statement a directive applies to
#: parked the pragmas before the loop's own hoisted terminal-bound
#: declaration, and `-fopenmp` then rejected them —
#: `error: '_do_end_10' was not declared in this scope` (the pragma had
#: attached to a declaration, not a loop).
_GUARDED_REGION_FIXED = """      SUBROUTINE SB(N)
      INTEGER N, I, S
      S = 0
#if defined(_OPENMP)
!$OMP PARALLEL
!$OMP MASTER
#endif
      DO 10 I = 1, N
      S = S + I
   10 CONTINUE
#if defined(_OPENMP)
!$OMP END MASTER
!$OMP END PARALLEL
#endif
      WRITE (6, *) S
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def test_a_cpp_directive_between_the_directive_and_its_loop(tmp_path):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    (src / "sb.F").write_text(_GUARDED_REGION_FIXED)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob("**/sb.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()

    lines = text.splitlines()
    pragma = [i for i, ln in enumerate(lines) if ln.startswith("#pragma omp")]
    assert pragma, f"no pragma emitted:\n{text}"

    # The pragmas form ONE run whose last line sits directly on the loop:
    # the statement a directive applies to may emit declarations of its own,
    # and a pragma attached to one of those is what -fopenmp rejects
    # (`error: '_do_end_10' was not declared in this scope`).
    run_end = pragma[0]
    while run_end + 1 in pragma:
        run_end += 1
    # Nothing but pragmas between the first and the last of the run.
    assert len(pragma) == run_end - pragma[0] + 1, (
        f"the pragma run is split: {pragma}\n{text}")
    assert lines[run_end + 1].lstrip().startswith("for ("), (
        f"the pragma run ends at line {run_end + 1}, not on the loop:\n"
        + "\n".join(lines[max(0, pragma[0] - 1):run_end + 4]))

    # ...and the whole thing must compile with the flag, which is the defect
    # as the compiler saw it.
    cc = _run(["g++", "-std=c++17", "-fopenmp", "-fsyntax-only",
               "-I", str(out), "-I", str(ROOT / "src"), str(cpp[0])])
    assert cc.returncode == 0, cc.stderr[-1500:]

    # And without it, which is what makes the pragma harmless when the corpus
    # needs no OpenMP at all.
    cc = _run(["g++", "-std=c++17", "-fsyntax-only",
               "-I", str(out), "-I", str(ROOT / "src"), str(cpp[0])])
    assert cc.returncode == 0, cc.stderr[-1500:]
