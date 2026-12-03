"""Single-character literal delimiter stripping and escaping in Path A.

Fortran character literals containing quotes or backslashes (``'"'``,
``'\\'``, ``''''``, ``'a"b'``) must strip exactly one outer delimiter pair
and C-escape the payload via ``src.type_mapping.character_literal_payload`` /
``character_literal_cpp`` / ``literal_to_cpp`` and
``src.lowering.bound_expr._lower_literal_node``, rather than character-class
stripping that mangles trailing quotes or backslashes.
"""

from __future__ import annotations

from pathlib import Path

from src.cpp_ir.expressions import CppStringLiteral
from src.lowering.bound_expr import _lower_literal_node
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.type_mapping import (
    character_literal_cpp,
    character_literal_payload,
    literal_to_cpp,
)


def _lower_char(fortran_literal: str) -> str:
    expr = _lower_literal_node(fortran_literal, "CHARACTER", kw=None, real_width=4)
    assert isinstance(expr, CppStringLiteral), (
        f"{fortran_literal!r} lowered to {type(expr).__name__} instead of CppStringLiteral"
    )
    return expr.value


class TestSingleCharEscaping:
    def test_plain_character_keeps_its_value(self) -> None:
        assert character_literal_payload("'a'") == "a"
        assert _lower_char("'a'") == '"a"'

    def test_quote_only_literal_is_properly_escaped(self) -> None:
        # Must strip ONE outer delimiter pair, leaving payload '"' -> '"\\""'.
        assert character_literal_payload("'\"'") == '"'
        assert character_literal_cpp('"') == '"\\""'
        assert literal_to_cpp("CHARACTER", "'\"'") == '"\\""'
        assert _lower_char("'\"'") == '"\\""'

    def test_backslash_only_literal_is_properly_escaped(self) -> None:
        assert character_literal_payload("'\\'") == "\\"
        assert literal_to_cpp("CHARACTER", "'\\'") == '"\\\\"'
        assert _lower_char("'\\'") == '"\\\\"'

    def test_apostrophe_only_literal_collapses_doubled_quote(self) -> None:
        assert character_literal_payload("''''") == "'"
        assert literal_to_cpp("CHARACTER", "''''") == '"\'"'
        assert _lower_char("''''") == '"\'"'

    def test_quote_in_the_middle_keeps_full_string(self) -> None:
        assert character_literal_payload("'a\"b'") == 'a"b'
        assert _lower_char("'a\"b'") == '"a\\"b"'


class TestPipelineCharLiteralEmission:
    def test_quote_and_backslash_literals_survive_full_pipeline(self, tmp_path: Path) -> None:
        src = tmp_path / "char_lits.f90"
        src.write_text(
            "program p\n"
            "  implicit none\n"
            "  character(len=1) :: q1, q2, q3\n"
            "  character(len=3) :: s\n"
            "  q1 = '\"'\n"
            "  q2 = '\\'\n"
            "  q3 = ''''\n"
            "  s = 'a\"b'\n"
            "  print *, q1, q2, q3, s\n"
            "end program p\n",
            encoding="utf-8",
        )
        pre = _build_preproc_file_record(
            {"id": "char_lits", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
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
        assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert '"\\""' in cpp
        assert '"\\\\"' in cpp
        assert '"\'"' in cpp
        assert '"a\\"b"' in cpp
