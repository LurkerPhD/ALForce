"""
Unit tests for ``src/diagnostics.py`` — unified diagnostic system.

Covers SourceLocation, Diagnostic factories/formatting, DiagnosticCollector
aggregation, and error-code registry.
"""

import pytest

from alforce.diagnostics import (
    SourceLocation, Diagnostic, DiagnosticSeverity, DiagnosticCollector,
    unknown_location, SourceMap, E_LEX_INVALID_CHAR, E_PARSE_UNEXPECTED,
)


# ── SourceLocation ──────────────────────────────────────────────

class TestSourceLocation:
    def test_str_with_file(self):
        assert str(SourceLocation(file="foo.f", line=10, col=5)) == "foo.f:10:5"

    def test_str_unknown_file(self):
        assert str(SourceLocation(line=1, col=1)) == "<unknown>:1:1"

    def test_frozen(self):
        loc = SourceLocation(file="f", line=1, col=2)
        with pytest.raises(Exception):
            loc.line = 99

    def test_unknown_location_singleton(self):
        assert unknown_location() is unknown_location()


# ── Diagnostic factories ────────────────────────────────────────

class TestDiagnostic:
    def test_error_factory(self):
        d = Diagnostic.error("E001", "boom")
        assert d.severity == DiagnosticSeverity.ERROR
        assert d.code == "E001"
        assert d.location is unknown_location()

    def test_warning_factory(self):
        d = Diagnostic.warning("W001", "careful")
        assert d.severity == DiagnosticSeverity.WARNING

    def test_note_factory(self):
        d = Diagnostic.note("N001", "info")
        assert d.severity == DiagnosticSeverity.NOTE

    def test_factory_with_location(self):
        loc = SourceLocation(file="f", line=3, col=1)
        d = Diagnostic.error("E1", "m", loc)
        assert d.location is loc

    def test_factory_with_hint(self):
        d = Diagnostic.error("E1", "m", hint="try X")
        assert d.hint == "try X"

    def test_str_format(self):
        d = Diagnostic.error("E001", "bad token",
                             SourceLocation(file="f.f", line=4, col=2))
        assert str(d) == "f.f:4:2: error[E001]: bad token"

    def test_str_with_hint(self):
        d = Diagnostic.error("E001", "m", hint="add a")
        assert "hint: add a" in str(d)


# ── Notes chain (multi-position) ────────────────────────────────

class TestDiagnosticNotes:
    def test_add_note(self):
        d = Diagnostic.error("E001", "conflict",
                             SourceLocation(file="a.f", line=1, col=2))
        d.add_note("declared here", SourceLocation(file="b.f", line=5, col=1))
        s = str(d)
        assert "conflict" in s
        assert "b.f:5:1: note[N1]: declared here" in s

    def test_add_note_default_location(self):
        d = Diagnostic.error("E001", "m")
        d.add_note("see below")
        assert "note[N1]: see below" in str(d)

    def test_render_keeps_the_hint_attached_to_the_secondary_location(self):
        diagnostic = Diagnostic.error(
            "E1", "invalid reference", SourceLocation("main.f", 7, 4),
            hint="check the reference",
        )
        diagnostic.notes.append(Diagnostic.note(
            "N1", "declared here", SourceLocation("defs.f", 2, 1),
            hint="check the declaration",
        ))

        assert str(diagnostic).splitlines() == [
            "main.f:7:4: error[E1]: invalid reference",
            "  hint: check the reference",
            "defs.f:2:1: note[N1]: declared here",
            "  hint: check the declaration",
        ]


# ── Implicit entities and parser diagnostics carry source lines ──

class TestImplicitDiagLocation:
    def test_implicit_entities_and_parser_diags_preserve_line_numbers(self, tmp_path):
        """Path A preserves line/col provenance on implicit entities and parse diagnostics."""
        from alforce.hir.semantic_values import IntrinsicCategory, IntrinsicTypeExpr
        from alforce.passes.infrastructure import PassContext
        from alforce.passes.pipeline_def import create_full_pipeline
        from alforce.steps.step2_preproc import _build_preproc_file_record
        from alforce.steps.step3_parse import _parse_file_worker, parse_file

        src = tmp_path / "t.f"
        src.write_text(
            "      program p\n"
            "      implicit real (a-h, o-z)\n"
            "      x = 1.0\n"
            "      y = x + 2.0\n"
            "      write(6,*) y\n"
            "      end\n",
            encoding="utf-8",
        )
        preproc = _build_preproc_file_record(
            {"id": "t", "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        ctx = PassContext.from_config({
            "int_width": 4, "real_width": 4, "name_suffix": "_",
            "fortran_compiler": "gfortran", "saveall": False,
        })
        res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        assert ctx.bound_program is not None

        implicit_names: dict[str, int] = {}
        for entity in ctx.bound_program.entities:
            names = {np.emitted_name for np in ctx.bound_program.names_for(entity.entity_id)}
            for nm in ("x", "y"):
                if nm in names:
                    decl = entity.declarations[0]
                    assert isinstance(decl.type.cases[0].value, IntrinsicTypeExpr)
                    assert decl.type.cases[0].value.category is IntrinsicCategory.REAL
                    span = entity.entity_id.declaration_node.origin.source_span
                    assert span.start_line > 0
                    implicit_names[nm] = span.start_line
        assert set(implicit_names) == {"x", "y"}

        bad = parse_file("      integer :: (\n      end\n", "bad.f", False)
        assert bad["status"] == "error"
        assert bad["errors"]
        assert "line=1" in bad["errors"][0]


# ── Source line + caret rendering ──────────────────────────────

class TestSourceCaret:
    def test_render_with_source(self):
        sm = SourceMap()
        sm.add_file("a.f", "      integer x\n      y = z")
        d = Diagnostic.error("E001", "undeclared",
                             SourceLocation(file="a.f", line=2, col=7))
        s = d.render_with_source(sm)
        assert "a.f:2:7: error[E001]: undeclared" in s
        assert "y = z" in s
        assert "      ^" in s

    def test_render_without_source_is_plain(self):
        d = Diagnostic.error("E001", "m", SourceLocation(file="a.f", line=2, col=1))
        assert d.render_with_source(None) == str(d)

    def test_render_missing_file_degrades(self):
        sm = SourceMap()
        d = Diagnostic.error("E001", "m", SourceLocation(file="nope.f", line=9, col=1))
        assert d.render_with_source(sm) == str(d)

    def test_source_map_loads_from_disk(self, tmp_path):
        f = tmp_path / "s.f"
        f.write_text("line1\nline2\n")
        sm = SourceMap(root_dirs=[str(tmp_path)])
        assert sm.get_line("s.f", 2) == "line2"
        assert sm.get_line("s.f", 99) is None

    def test_report_with_source(self):
        sm = SourceMap()
        sm.add_file("a.f", "xxx\nfoo")
        c = DiagnosticCollector()
        c.error("E001", "boom", SourceLocation(file="a.f", line=1, col=2))
        assert "xxx" in c.report(source=sm)


# ── DiagnosticCollector ─────────────────────────────────────────

class TestCollector:
    def test_emit(self):
        c = DiagnosticCollector()
        c.emit(Diagnostic.error("E1", "m"))
        assert len(c.diagnostics) == 1

    def test_error_shorthand(self):
        c = DiagnosticCollector()
        c.error("E1", "m")
        assert c.error_count == 1

    def test_warning_note_shorthands(self):
        c = DiagnosticCollector()
        c.warning("W1", "m")
        c.note("N1", "m")
        assert c.warning_count == 1
        assert c.error_count == 0

    def test_has_errors(self):
        c = DiagnosticCollector()
        assert not c.has_errors
        c.error("E1", "m")
        assert c.has_errors

    def test_errors_iterator(self):
        c = DiagnosticCollector()
        c.error("E1", "m")
        c.warning("W1", "m")
        c.error("E2", "m")
        assert len(list(c.errors())) == 2
        assert len(list(c.warnings())) == 1

    def test_report_truncates_errors(self):
        c = DiagnosticCollector()
        for i in range(60):
            c.error(f"E{i}", "m")
        report = c.report(max_errors=50)
        assert "more errors" in report

    def test_report_truncates_warnings(self):
        c = DiagnosticCollector()
        for i in range(60):
            c.warning(f"W{i}", "m")
        report = c.report(min_severity=DiagnosticSeverity.WARNING, max_errors=50)
        assert "more warnings" in report

    def test_report_hides_warnings_by_default(self):
        c = DiagnosticCollector()
        c.warning("W1", "hidden")
        c.note("N1", "hidden too")
        assert c.report() == ""

    def test_report_default_shows_only_errors(self):
        c = DiagnosticCollector()
        c.warning("W1", "noise")
        c.error("E1", "boom")
        assert "boom" in c.report()
        assert "noise" not in c.report()

    def test_report_includes_note_when_requested(self):
        c = DiagnosticCollector()
        c.note("N1", "info")
        assert "info" in c.report(min_severity=DiagnosticSeverity.NOTE)

    def test_to_json(self):
        c = DiagnosticCollector()
        c.error("E001", "m", SourceLocation(file="f", line=1, col=2), hint="h")
        j = c.to_json()
        assert j[0]["code"] == "E001"
        assert j[0]["severity"] == "error"
        assert j[0]["line"] == 1
        assert j[0]["hint"] == "h"


# ── Error-code registry ─────────────────────────────────────────

class TestErrorCodes:
    def test_lexer_codes(self):
        assert E_LEX_INVALID_CHAR == "E001"

    def test_parser_codes(self):
        assert E_PARSE_UNEXPECTED == "E010"

    def test_codes_are_unique(self):
        # All E/W code constants must be distinct
        import alforce.diagnostics as D
        seen = {}
        for name in dir(D):
            val = getattr(D, name)
            if isinstance(val, str) and val.startswith(("E", "W")) and len(val) == 4:
                assert val not in seen, f"duplicate code {val}"
                seen[val] = name
