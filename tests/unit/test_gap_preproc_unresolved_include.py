"""Negative-case unit tests: an unresolvable cpp ``#include`` is a
preprocessing diagnostic, not a silent drop.

In Path A, ``_build_source_models`` / ``build_source_event_bundle`` builds a
``SourceEventBundle`` whose ``diagnostics`` record ``SOURCE_INCLUDE_NOT_FOUND``
for missing includes, while omitting the unexpanded directive tokens from the
``SourceTokenDAG`` stream.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.source_event_builder import build_source_event_bundle
from alforce.hir.source_model import SourceIncludeEvent, SourceIncludeKind, SourceToken
from alforce.steps.step2_preproc import _build_preproc_file_record, _build_source_models
from alforce.steps.step3_parse import _parse_file_worker


def _write_tmp(tmp_path: Path, name: str, body: str) -> str:
    p = tmp_path / name
    p.write_text(body, encoding="utf-8")
    return str(p)


def _preproc_and_parse(src_path: str, include_dirs: list[str]):
    p = Path(src_path)
    bundle, dag, _is_free = _build_source_models(
        src_path,
        include_dirs,
        fc="gfortran",
        fixed_format=None,
        candidate_records=[],
    )
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": src_path, "flags": {}},
        include_dirs,
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    return bundle, dag, parsed


def _dag_text(dag) -> str:
    return "".join(item.spelling for item in dag.items if isinstance(item, SourceToken))


class TestUnresolvedCppInclude:
    def test_unresolved_include_marks_error(self, tmp_path: Path) -> None:
        """A cpp #include that resolves nowhere produces SOURCE_INCLUDE_NOT_FOUND."""
        src = _write_tmp(
            tmp_path,
            "foo.F90",
            "SUBROUTINE FOO\n  IMPLICIT NONE\n#include <MISSING_INC.F90.inc>\nEND SUBROUTINE FOO\n",
        )
        bundle, _dag, _parsed = _preproc_and_parse(src, include_dirs=[])
        assert any(
            d.code == "SOURCE_INCLUDE_NOT_FOUND" and "MISSING_INC.F90.inc" in d.message
            for d in bundle.diagnostics
        )

    def test_unresolved_include_removed_from_text(self, tmp_path: Path) -> None:
        """The unresolved directive must not leak into the SourceTokenDAG token stream."""
        src = _write_tmp(
            tmp_path,
            "bar.F90",
            "SUBROUTINE BAR\n#include <NOPE.F90.inc>\nEND SUBROUTINE BAR\n",
        )
        bundle, dag, _parsed = _preproc_and_parse(src, include_dirs=[])
        assert any(d.code == "SOURCE_INCLUDE_NOT_FOUND" for d in bundle.diagnostics)
        text = _dag_text(dag)
        assert "#include" not in text
        assert "NOPE.F90.inc" not in text

    def test_resolved_include_is_ok(self, tmp_path: Path) -> None:
        """A resolvable include stays a success and expands its Fortran body."""
        (tmp_path / "REAL_INC.F90.inc").write_text(
            "SUBROUTINE HELP\nEND SUBROUTINE HELP\n",
            encoding="utf-8",
        )
        src = _write_tmp(
            tmp_path,
            "baz.F90",
            "#include <REAL_INC.F90.inc>\nSUBROUTINE BAZ\nEND SUBROUTINE BAZ\n",
        )
        bundle, _dag, parsed = _preproc_and_parse(src, include_dirs=[str(tmp_path)])
        assert bundle.diagnostics == ()
        assert parsed["status"] == "ok", parsed.get("errors")
        unit_names = {u.get("name", "").lower() for u in parsed["units"]}
        assert {"baz", "help"} <= unit_names

    def test_fortran_include_statement_is_distinct_and_expanded(self, tmp_path: Path) -> None:
        """A Fortran INCLUDE statement records SourceIncludeKind.FORTRAN and resolves when present."""
        (tmp_path / "some_inc.inc").write_text("INTEGER :: inc_var\n", encoding="utf-8")
        src = _write_tmp(
            tmp_path,
            "qux.F90",
            "SUBROUTINE QUX\nINCLUDE 'some_inc.inc'\nEND SUBROUTINE QUX\n",
        )
        bundle = build_source_event_bundle(
            Path(src).read_text(encoding="utf-8"),
            src,
            lambda name, including: str(Path(including).parent / name)
            if (Path(including).parent / name).is_file()
            else None,
            lambda path: Path(path).read_text(encoding="utf-8") if Path(path).is_file() else None,
        )
        inc_events = [
            e.payload for e in bundle.files[0].events
            if isinstance(e.payload, SourceIncludeEvent)
        ]
        assert len(inc_events) == 1
        assert inc_events[0].kind is SourceIncludeKind.FORTRAN
        bundle2, dag, parsed = _preproc_and_parse(src, include_dirs=[])
        assert bundle2.diagnostics == ()
        assert parsed["status"] == "ok", parsed.get("errors")
        assert "INTEGER :: inc_var" in _dag_text(dag)
