"""C block-comment stripping must run only when C preprocessing applies.

Production corpus ``012-NASTRAN-95`` compiles lowercase ``.f`` files without
``-cpp`` / ``-fpp``.  Fixed-form comment lines such as ``C     /*`` are pure
Fortran comments when cpp is disabled, not unterminated C block comments.
"""

from __future__ import annotations

import json
from pathlib import Path

from alforce.compile_commands import parse_compile_commands
from alforce.hir.source_event_builder import token_dag_from_source_file
from alforce.parser.source_parse import build_source_models


def _dag_text(dag) -> str:
    parts: list[str] = []
    for item in dag.items:
        spelling = getattr(item, "spelling", None)
        if spelling is not None:
            parts.append(spelling)
    return "".join(parts)


class TestNonCppBlockCommentGating:
    def test_lowercase_f_without_cpp_preserves_code_after_slash_star(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "sample.f"
        src.write_text(
            "      SUBROUTINE SUB(X)\n"
            "C     /*\n"
            "      INTEGER X\n"
            "      X = 42\n"
            "      RETURN\n"
            "      END\n",
            encoding="utf-8",
        )
        _bundle, dag, _is_free = build_source_models(
            str(src), [], fc="gfortran", fixed_format=True, candidate_records=[],
        )
        text = _dag_text(dag)
        assert "X = 42" in text or ("X" in text and "42" in text), (
            f"code after fixed-form 'C     /*' was stripped without -cpp: {text!r}"
        )
        assert "RETURN" in text

    def test_lowercase_f_with_explicit_cpp_strips_block_comment(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "sample_cpp.f"
        src.write_text(
            "      SUBROUTINE SUB(X)\n"
            "C     /* comment\n"
            "      swallowed\n"
            "      */\n"
            "      INTEGER X\n"
            "      X = 7\n"
            "      END\n",
            encoding="utf-8",
        )
        _bundle, dag, _is_free = build_source_models(
            str(src), [], fc="gfortran", fixed_format=True,
            candidate_records=[], cpp=True,
        )
        text = _dag_text(dag)
        assert "swallowed" not in text
        assert "7" in text

    def test_uppercase_F_strips_block_comment_by_default(self, tmp_path: Path) -> None:
        src = tmp_path / "sample.F"
        src.write_text(
            "      SUBROUTINE SUB(X)\n"
            "      /* hidden */\n"
            "      INTEGER X\n"
            "      X = 9\n"
            "      END\n",
            encoding="utf-8",
        )
        _bundle, dag, _is_free = build_source_models(
            str(src), [], fc="gfortran", fixed_format=True, candidate_records=[],
        )
        text = _dag_text(dag)
        assert "hidden" not in text
        assert "9" in text

    def test_lowercase_f_include_header_strips_block_comment_only_inside_include(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "hdr.h").write_text(
            "/* header_comment_hidden */\n"
            "      INTEGER Y\n",
            encoding="utf-8",
        )
        src = tmp_path / "outer.f"
        src.write_text(
            '#include "hdr.h"\n'
            "      SUBROUTINE SUB(X)\n"
            "C     /*\n"
            "      INTEGER X\n"
            "      X = 11\n"
            "      END\n",
            encoding="utf-8",
        )
        _bundle, dag, _is_free = build_source_models(
            str(src), [str(tmp_path)], fc="gfortran", fixed_format=True,
            candidate_records=[],
        )
        text = _dag_text(dag)
        assert "header_comment_hidden" not in text
        assert "11" in text

    def test_parse_compile_commands_cpp_flags(self, tmp_path: Path) -> None:
        cc = tmp_path / "compile_commands.json"
        cc.write_text(
            json.dumps([
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "a.f"),
                    "command": "gfortran -c a.f",
                },
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "b.f"),
                    "command": "gfortran -cpp -c b.f",
                },
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "c.F90"),
                    "command": "gfortran -cpp -nocpp -c c.F90",
                },
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "d.f"),
                    "command": "gfortran -fpreprocessed -c d.f",
                    "preprocess": "gfortran -cpp -E d.f -o d.i",
                },
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "e.f"),
                    "command": "gfortran -fpp -c e.f",
                },
                {
                    "directory": str(tmp_path),
                    "file": str(tmp_path / "f.f"),
                    "command": "gfortran -fpp -nofpp -c f.f",
                },
            ]),
            encoding="utf-8",
        )
        cmds = {c.file.name: c.flags.cpp for c in parse_compile_commands(cc)}
        assert cmds == {
            "a.f": None,
            "b.f": True,
            "c.F90": False,
            "d.f": True,
            "e.f": True,
            "f.f": False,
        }

    def test_token_dag_from_source_file_respects_cpp_flag(self, tmp_path: Path) -> None:
        from alforce.hir.source_event_builder import build_source_event_file

        sf = build_source_event_file(
            "      SUBROUTINE SUB(X)\nC     /*\n      INTEGER X\n      X = 5\n      END\n",
            str(tmp_path / "plain.f"),
        )
        dag = token_dag_from_source_file(sf, fixed_form=True)
        assert "5" in _dag_text(dag)
        assert dag.normalization.cpp is False

    def test_full_pipeline_lowercase_f_without_cpp_preserves_code_and_hollerith(
        self, tmp_path: Path
    ) -> None:
        """Full pipeline + plain gfortran (without -cpp) on fixed-form .f.

        Kept in tests/unit rather than tests/e2e_single because CMake 4.2's
        Ninja Fortran_PREPROCESS_SCAN rule hardcodes ``gfortran -cpp`` even on
        lowercase ``.f`` files.
        """
        import shutil
        import subprocess
        import pytest
        from alforce.passes.infrastructure import PassContext
        from alforce.passes.pipeline_def import create_full_pipeline
        from tests.unit._helpers import parse_source_file

        gfortran = shutil.which("gfortran")
        if gfortran is None:
            pytest.skip("gfortran is required for reference check")

        src = tmp_path / "gap_fixed_form_non_cpp_slash_star.f"
        src.write_text(
            "      PROGRAM GAPNONCPP\n"
            "C     /*\n"
            "      INTEGER X\n"
            "      CHARACTER*4 H\n"
            "      X = 42\n"
            "      DATA H /4H*/AL/\n"
            "      PRINT *, 'X=', X\n"
            "      PRINT *, 'H=', H\n"
            "      END\n",
            encoding="utf-8",
        )
        exe = tmp_path / "ref"
        subprocess.run([gfortran, str(src), "-o", str(exe)], check=True)
        ref = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
        assert "42" in ref.stdout and "*/AL" in ref.stdout, ref.stdout

        parsed = parse_source_file(src)
        assert parsed["status"] == "ok", parsed.get("errors")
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
        errors = list(res.diagnostics.errors())
        assert not errors, [str(d) for d in errors]
        cpp = ctx._emitted[str(src)]["cpp"]
        assert "42" in cpp and "*/AL" in cpp, cpp
