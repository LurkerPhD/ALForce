"""Every CppIR validation diagnostic must say WHERE to look.

Round-20 audit, group D finding 1.  ``src/cpp_ir/validation._diag`` built
``Diagnostic.error(code, message)`` and passed no location, so every V00n
rendered as ``<unknown>: error[V004]: ...``: a code with no address.  A
project with thousands of source files gives the reader no way to tell which
file to open, and ``Diagnostic.render_with_source`` (the caret excerpt) can
never fire because it returns early when ``location.line`` is 0.

The information was there the whole time and unused:

  * ``CppStatement.source_loc`` — stamped during lowering from the HIR
    statement (src/lowering/stmt_hir.py) — carries the originating Fortran
    line for the construct a check fires on;
  * ``CppTranslationUnit.source_path`` names the file.

The sibling pass ``callee_signature_pass`` already reports with
``location=getattr(stmt, 'source_loc', None)``, so this is a gap in one
caller, not a missing capability.  These tests pin the address on each code,
and pin the fallback: a node with no position must still name its FILE.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from alforce.cpp_ir.cpp_types import CppFundamentalType  # noqa: E402
from alforce.cpp_ir.nodes import (  # noqa: E402
    CppCompound, CppExternBlock, CppFunction, CppGoto, CppIf, CppLabel,
    CppTranslationUnit, CppVarDecl,
)
from alforce.cpp_ir.validation import validate_translation_unit  # noqa: E402
from alforce.diagnostics import SourceLocation  # noqa: E402

SRC = "mis/alg.f"


def _func(name="f_", body=None, return_type=...):
    return CppFunction(
        name=name,
        return_type=(CppFundamentalType("void", 0) if return_type is ...
                     else return_type),
        params=[],
        body=body or [],
    )


def _tu(*functions) -> CppTranslationUnit:
    return CppTranslationUnit(
        source_path=SRC, header_name="alg.h",
        extern_c_blocks=[CppExternBlock(functions=list(functions))],
    )


def _at(line: int) -> SourceLocation:
    return SourceLocation(file=SRC, line=line, col=1)


def _one(diags):
    assert len(diags) == 1, f"expected exactly one diagnostic, got {diags}"
    return diags[0]


# ── V001: orphan goto ────────────────────────────────────────────────────

def test_orphan_goto_reports_the_goto_position():
    """The reader must be sent to the offending GOTO, not to the file."""
    stmt = CppGoto(label=100)
    stmt.source_loc = _at(42)
    d = _one(validate_translation_unit(_tu(_func(body=[stmt]))))
    assert d.code == "V001"
    assert d.location.line == 42, (
        f"V001 has no line: {d.location} — a code with no address")
    assert d.location.file == SRC
    assert str(d).startswith(f"{SRC}:42:1"), f"rendered as {str(d)!r}"


def test_orphan_goto_finds_the_position_inside_a_nested_body():
    """A goto nested in an IF body must report its own line, not the unit's."""
    inner = CppGoto(label=7)
    inner.source_loc = _at(88)
    outer = CppGoto(label=9)
    outer.source_loc = _at(5)
    body = [outer, CppIf(cond_obj=None, then_body=[inner], else_body=[])]
    diags = validate_translation_unit(_tu(_func(body=body)))
    lines = sorted(d.location.line for d in diags)
    assert lines == [5, 88], (
        f"expected positions 5 and 88, got {lines} — a nested orphan goto "
        "did not carry its own position")


# ── V004: VarDecl with no type ───────────────────────────────────────────

def test_var_decl_none_type_reports_its_position():
    decl = CppVarDecl(name="x", type=None)
    decl.source_loc = _at(17)
    d = _one(validate_translation_unit(_tu(_func(body=[decl]))))
    assert d.code == "V004"
    assert d.location.line == 17, (
        f"V004 has no line: {d.location}")
    assert str(d).startswith(f"{SRC}:17:1")


def test_var_decl_reports_its_position_when_nested():
    decl = CppVarDecl(name="y", type=None)
    decl.source_loc = _at(23)
    body = [CppCompound(stmts=[decl])]
    d = _one(validate_translation_unit(_tu(_func(body=body))))
    assert d.location.line == 23


# ── the fallback: file without line is still an address ──────────────────

def test_a_check_with_no_statement_position_still_names_the_file():
    """V005 fires on a CppFunction, which carries no source_loc.  The reader
    must still learn which FILE the duplicate is in."""
    d = _one(validate_translation_unit(_tu(_func("dup_"), _func("dup_"))))
    assert d.code == "V005"
    assert d.location.file == SRC, (
        f"V005 names no file: {d.location} — the diagnostic is unaddressable")
    assert d.location.line == 0, (
        "no line is known here, so (0,0) must stay 0 rather than claim one")


def test_a_translation_unit_with_no_source_path_degrades_gracefully():
    """Nothing to report: the shared unknown-location singleton, as before —
    never a fabricated position."""
    tu = CppTranslationUnit(
        source_path="", header_name="t.h",
        extern_c_blocks=[CppExternBlock(functions=[_func("dup_"), _func("dup_")])],
    )
    d = _one(validate_translation_unit(tu))
    assert d.location.file == ""
    assert d.location.line == 0
    # str() must not claim a position exists.
    assert str(d).startswith("<unknown>: error[V005]"), str(d)


# ── V002 / V003 keep their file even without a statement ─────────────────

def test_none_return_type_names_the_file():
    d = _one(validate_translation_unit(_tu(_func("g_", return_type=None))))
    assert d.code == "V002"
    assert d.location.file == SRC


def test_none_param_type_names_the_file():
    from alforce.cpp_ir.nodes import CppParam
    f = CppFunction(name="h_", return_type=CppFundamentalType("void", 0),
                    params=[CppParam(name="p", type=None)], body=[])
    d = _one(validate_translation_unit(_tu(f)))
    assert d.code == "V003"
    assert d.location.file == SRC


# ── a clean unit stays silent ────────────────────────────────────────────

def test_a_valid_unit_produces_no_diagnostics():
    label = CppLabel(label=100)
    label.source_loc = _at(3)
    goto = CppGoto(label=100)
    goto.source_loc = _at(4)
    decl = CppVarDecl(name="ok", type=CppFundamentalType("int", 4))
    decl.source_loc = _at(5)
    assert validate_translation_unit(
        _tu(_func(body=[label, goto, decl]))) == []
