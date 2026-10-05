"""Negative-case unit tests: an unresolvable cpp ``#include`` is a conversion
error, not a silent drop.

MYSTRAN's ``PRINT_BUILD_INFO.F90`` uses ``#include <*_GENERATED.F90.inc>`` to
pull in CMake-configure-time-generated Fortran code.  When alforce's include
path misses the generated ``.inc`` (the original Fortran build resolves it
via its ``-I``), the include is unresolvable.  Silently dropping it would
emit a ``.cpp`` that calls undefined symbols (the ``PRINT_BUILD_INFO``
BUILD_FAIL).  ``preprocess_file`` must instead mark the file ``status: error``
and record the unresolved directives so the pipeline reports a conversion
failure.
"""

import os

import pytest

from src.steps.step2_preproc import preprocess_file


def _write_tmp(tmp_path, name, body):
    p = tmp_path / name
    p.write_text(body)
    return str(p)


class TestUnresolvedCppInclude:
    def test_unresolved_include_marks_error(self, tmp_path):
        """A cpp #include that resolves nowhere is a conversion error."""
        src = _write_tmp(tmp_path, "foo.F90", (
            "SUBROUTINE FOO\n"
            "  IMPLICIT NONE\n"
            "#include <MISSING_INC.F90.inc>\n"
            "END SUBROUTINE FOO\n"))
        res = preprocess_file(src, include_dirs=[])
        assert res["status"] == "error"
        assert "#include <MISSING_INC.F90.inc>" in res["unresolved_includes"]

    def test_unresolved_include_removed_from_text(self, tmp_path):
        """The unresolved directive must not leak into the preprocessed text
        (which would be emitted as broken C++)."""
        src = _write_tmp(tmp_path, "bar.F90", (
            "SUBROUTINE BAR\n"
            "#include <NOPE.F90.inc>\n"
            "END SUBROUTINE BAR\n"))
        res = preprocess_file(src, include_dirs=[])
        assert "#include" not in res["preprocessed_text"]
        assert "NOPE.F90.inc" not in res["preprocessed_text"]

    def test_resolved_include_is_ok(self, tmp_path):
        """A resolvable include stays a success (no false negative)."""
        (tmp_path / "REAL_INC.F90.inc").write_text(
            "SUBROUTINE HELP\nEND SUBROUTINE HELP\n")
        src = _write_tmp(tmp_path, "baz.F90", (
            "SUBROUTINE BAZ\n"
            "#include <REAL_INC.F90.inc>\n"
            "END SUBROUTINE BAZ\n"))
        # source dir is on the include path implicitly.
        res = preprocess_file(src, include_dirs=[])
        assert res["status"] == "ok"
        assert res["unresolved_includes"] == []
        assert "SUBROUTINE HELP" in res["preprocessed_text"]

    def test_fortran_include_statement_is_kept(self, tmp_path):
        """A Fortran INCLUDE statement (not cpp #include) stays verbatim —
        the parser/semantic layer must still see it."""
        src = _write_tmp(tmp_path, "qux.F90", (
            "SUBROUTINE QUX\n"
            "INCLUDE 'some_inc.inc'\n"
            "END SUBROUTINE QUX\n"))
        res = preprocess_file(src, include_dirs=[])
        assert res["status"] == "ok"
        assert "INCLUDE 'some_inc.inc'" in res["preprocessed_text"]
