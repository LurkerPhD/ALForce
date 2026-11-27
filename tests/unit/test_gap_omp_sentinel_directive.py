"""An OpenMP sentinelled directive is a STATEMENT, not a comment.

F2018 6.2 defines the sentinels ``!$omp`` / ``c$omp`` / ``*$omp``: the text
that follows one is a DIRECTIVE, not commentary.  These tests verify the
lexer tokens, fixed-form normalization in ``src.hir.source_normalization``,
directive payload mapping in ``src.lowering.bound_omp``, and end-to-end
emission of ``#pragma omp`` in Path A.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.abi.mangle import safe_ident
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.emitter import emit_translation_unit
from src.cpp_ir.nodes import (
    CppExternBlock,
    CppFunction,
    CppOmpDirective,
    CppParam,
    CppTranslationUnit,
)
from src.hir.source_normalization import _join_fixed_format
from src.lexer.lexer import TokenKind, omp_directive_payload, tokenize
from src.lowering.bound_omp import lower_omp_directive, omp_payload_to_c
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _omp_payloads(src: str, *, free: bool) -> list:
    """The payloads of every OMP_DIRECTIVE token in *src*."""
    return [t.value for t in tokenize(src, free_format=free)
            if t.kind == TokenKind.OMP_DIRECTIVE]


class TestSentinelSpelling:
    """Every sentinel the standard defines is recognised, nothing else is."""

    @pytest.mark.parametrize("line", [
        "!$omp parallel do",
        "  !$omp parallel do",
        "\t!$omp parallel do",
        "c$omp parallel",
        "*$omp parallel",
        "C$OMP PARALLEL",
        "!$OMP$   PRIVATE(I)",
    ])
    def test_a_sentinel_yields_a_payload(self, line: str) -> None:
        assert omp_directive_payload(line) is not None, line

    @pytest.mark.parametrize("line", [
        "! a plain comment",
        "!$ conditional compilation, not OpenMP",
        "!$ompif is not a directive spelling",
        "     X = 1",
        "c     this is a fixed-form comment",
        "*     so is this",
    ])
    def test_a_non_sentinel_is_not_a_directive(self, line: str) -> None:
        assert omp_directive_payload(line) is None, line


class TestFreeFormat:
    def test_directive_is_a_token_not_a_comment(self) -> None:
        assert _omp_payloads("!$omp parallel do reduction(+:acc)\n",
                             free=True) == ["parallel do reduction(+:acc)"]

    def test_indented_directive(self) -> None:
        assert _omp_payloads("  !$omp parallel\n", free=True) == ["parallel"]

    def test_plain_comment_stays_a_comment(self) -> None:
        assert _omp_payloads("! nothing to see\n", free=True) == []

    def test_continued_directive_repeats_the_sentinel(self) -> None:
        src = ("!$omp parallel do &\n"
               "!$omp if (parallel_)\n"
               "do i = 1, n\n"
               "end do\n")
        assert _omp_payloads(src, free=True) == [
            "parallel do if (parallel_)"]

    def test_dollar_continuation_marker_continues_the_previous_directive(self) -> None:
        src = ("!$OMP PARALLEL PRIVATE(A)\n"
               "!$OMP$ PRIVATE(B)\n"
               "      x = 1\n")
        assert _omp_payloads(src, free=True) == [
            "PARALLEL PRIVATE(A) PRIVATE(B)"]

    def test_two_independent_directives_do_not_merge(self) -> None:
        src = ("!$omp end task\n"
               "!$omp task depend(in:x)\n"
               "      x = 1\n")
        assert _omp_payloads(src, free=True) == [
            "end task", "task depend(in:x)"]


class TestFixedFormat:
    def test_c_sentinel_is_not_a_comment(self) -> None:
        assert _omp_payloads("C$OMP PARALLEL\n", free=False) == ["PARALLEL"]

    def test_star_sentinel_is_not_a_comment(self) -> None:
        assert _omp_payloads("*$OMP PARALLEL\n", free=False) == ["PARALLEL"]

    def test_plain_fixed_comment_is_still_a_comment(self) -> None:
        assert _omp_payloads("C     THIS IS A COMMENT\n", free=False) == []


class TestFixedFormatPreprocessor:
    """The column-1 comment rule must not drop the sentinel before the lexer runs."""

    def test_directive_line_survives_the_join(self) -> None:
        joined = _join_fixed_format(["C$OMP PARALLEL", "      I = 1"])
        assert any("C$OMP PARALLEL" in line for line in joined), joined

    def test_a_column_6_continuation_joins_onto_the_directive(self) -> None:
        joined = _join_fixed_format(["C$OMP PARALLEL PRIV", "     &ATE(I)"])
        assert any("C$OMP PARALLEL PRIVATE(I)" in line for line in joined), joined


class TestPayloadTranslation:
    """Fortran -> C pragma payload.  Mechanical, and never a silent drop."""

    @pytest.mark.parametrize("fortran,c", [
        ("parallel do", "parallel for"),
        ("parallel do reduction(+:acc)", "parallel for reduction(+:acc)"),
        ("parallel do private(i)", "parallel for private(i)"),
        ("do", "for"),
        ("do schedule(dynamic)", "for schedule(dynamic)"),
        ("PARALLEL DO PRIVATE(K) REDUCTION(+:ACC)",
         "parallel for private(k) reduction(+:acc)"),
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
    def test_mapped_payloads(self, fortran: str, c: str) -> None:
        assert omp_payload_to_c(fortran) == (c, True)

    @pytest.mark.parametrize("fortran,c", [
        ("if (parallel_)", "if (parallel_)"),
    ])
    def test_a_clause_name_alone_is_emitted_but_not_mapped(self, fortran: str, c: str) -> None:
        assert omp_payload_to_c(fortran) == (c, False)

    @pytest.mark.parametrize("fortran", [
        "end do",
        "end parallel do",
        "end critical(name)",
        "end task",
        "end parallel",
        "end master",
    ])
    def test_end_forms_are_omitted(self, fortran: str) -> None:
        assert omp_payload_to_c(fortran) == (None, True)

    def test_an_unrecognised_payload_is_emitted_and_flagged(self) -> None:
        c, mapped = omp_payload_to_c("workshare")
        assert c == "workshare"
        assert mapped is False

    def test_clause_identifiers_go_through_the_abi_name_mangler(self) -> None:
        assert safe_ident("stat") == "stat_"
        assert omp_payload_to_c("parallel do reduction(+:stat)") == (
            "parallel for reduction(+:stat_)", True)

    def test_openmp_clause_keywords_are_not_mangled(self) -> None:
        assert omp_payload_to_c("parallel do schedule(dynamic) if (n > 0)") == (
            "parallel for schedule(dynamic) if (n > 0)", True)
        assert omp_payload_to_c("critical default(none)") == (
            "critical default(none)", True)

    def test_an_empty_payload_has_nothing_to_emit(self) -> None:
        assert omp_payload_to_c("") == (None, True)
        assert omp_payload_to_c("   ") == (None, True)


class TestEmission:
    def _emit(self, stmt) -> str:
        void = CppFundamentalType("void", 0)
        fn = CppFunction(
            name="sub",
            return_type=void,
            params=[CppParam(name="x", type=void, is_void_ptr=True)],
            body=[stmt],
        )
        tu = CppTranslationUnit(source_path="t.f", header_name="t.h")
        tu.extern_c_blocks = [CppExternBlock(functions=[fn])]
        return emit_translation_unit(tu)

    def test_pragma_is_emitted_at_column_zero(self) -> None:
        text = self._emit(CppOmpDirective(payload="parallel for"))
        assert "\n#pragma omp parallel for\n" in text

    def test_the_emitter_writes_only_the_keyword(self) -> None:
        text = self._emit(CppOmpDirective(payload="critical(a) schedule(dynamic)"))
        assert "#pragma omp critical(a) schedule(dynamic)" in text

    def test_an_unmapped_payload_is_flagged_for_the_pass(self) -> None:
        out = lower_omp_directive("workshare")
        assert len(out) == 1
        assert isinstance(out[0], CppOmpDirective)
        assert out[0].payload == "workshare"
        assert out[0].mapped is False

    def test_a_mapped_payload_is_not_flagged(self) -> None:
        out = lower_omp_directive("parallel do")
        assert len(out) == 1
        assert isinstance(out[0], CppOmpDirective)
        assert out[0].payload == "parallel for"
        assert out[0].mapped is True

    def test_end_to_end_parallel_do_emits_pragma_omp(self, tmp_path: Path) -> None:
        src = tmp_path / "omp_loop.f90"
        src.write_text(
            """\
subroutine sum_arr(a, n, acc)
  integer, intent(in) :: n, a(n)
  integer, intent(out) :: acc
  integer :: i
  acc = 0
  !$omp parallel do reduction(+:acc)
  do i = 1, n
    acc = acc + a(i)
  end do
  !$omp end parallel do
end subroutine sum_arr
""",
            encoding="utf-8",
        )
        pre = _build_preproc_file_record({"id": "omp_loop", "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, res.diagnostics.errors()
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "\n#pragma omp parallel for reduction(+:acc)\n" in cpp
        assert "#pragma omp end" not in cpp
