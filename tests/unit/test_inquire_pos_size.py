"""INQUIRE(POS=) and INQUIRE(SIZE=) must reach the generated C++.

Round-24 audit, finding F-8 (🟡 latent).  Both specifiers are legal and both
are parsed — then silently discarded:

  * ``ast_to_hir._io_inquire_specs`` enumerates thirteen INQUIRE specifiers and
    omits ``pos`` and ``size``, so ``SIZE`` dies at the HIR boundary (the
    parser's generic map has no ``"SIZE"`` entry at all, and the INQUIRE map
    has neither), while ``POS`` survives into ``HirIoStmt.pos`` — a field
    typed ``Optional[int]`` that belongs to READ/WRITE's ``POS=`` **input**
    and now holds a variable NAME, because ``parser._assign_inquire_spec``
    falls through to ``setattr(io, 'pos', val)`` for an unmapped specifier.

  * ``_lower_inquire`` builds ``CppInquireStmt`` from the thirteen ``*_var``
    fields only; ``CppInquireStmt`` has no pos/size field, and
    ``emitter._emit_inquire`` renders two hardcoded specifier lists.

  * The runtime ``inquire_unit_builder`` has no ``pos()``/``size()`` sink —
    although the gfortran ABI struct already carries ``strm_pos_out`` and
    ``size`` slots that are declared and never read.

The consequence is a silent wrong answer, not a failure::

    INQUIRE(UNIT=6, POS=IPOS)     ! IPOS stays 0
    INQUIRE(UNIT=6, SIZE=ISZ)     ! ISZ stays 0

Reported as latent because no corpus deck uses either — but it is the same
"field exists, one consumer reads it, the other does not" shape as the rest of
the round.

A distinct field is required rather than reusing ``HirIoStmt.pos``: that one is
the READ/WRITE stream-position INPUT, and overloading it would make one name
mean an input in one statement and an output in another.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.nodes import CppInquireStmt  # noqa: E402
from src.hir.nodes import HirIoStmt  # noqa: E402
from src.lowering.expr_hir import LowerContext  # noqa: E402
from src.lowering.io_hir import _lower_inquire  # noqa: E402
from src.passes.ast_to_hir import _io_inquire_specs  # noqa: E402


# ── the HIR boundary ─────────────────────────────────────────────────────

def test_size_survives_the_ast_to_hir_boundary():
    """``INQUIRE(UNIT=6, SIZE=ISZ)`` — SIZE must not be dropped here."""
    specs = _io_inquire_specs({"exist_var": None, "size_var": "isz",
                               "pos_var": "ipos"})
    assert "size_var" in specs and specs["size_var"] == "isz", (
        "SIZE= is dropped at the AST->HIR boundary, so the generated C++ "
        "leaves the variable untouched")


def test_pos_survives_the_ast_to_hir_boundary():
    specs = _io_inquire_specs({"pos_var": "ipos"})
    assert "pos_var" in specs and specs["pos_var"] == "ipos"


def test_the_node_has_distinct_pos_and_size_output_fields():
    """The INQUIRE outputs must NOT overload ``HirIoStmt.pos``, which is the
    READ/WRITE POS= input (an int)."""
    import dataclasses
    names = {f.name for f in dataclasses.fields(HirIoStmt)}
    assert "pos_var" in names, (
        "HirIoStmt has no pos_var; reusing `pos` would make one field an "
        "input for READ/WRITE and an output for INQUIRE")
    assert "size_var" in names


def test_cpp_inquire_stmt_carries_pos_and_size():
    import dataclasses
    names = {f.name for f in dataclasses.fields(CppInquireStmt)}
    assert "pos_var" in names and "size_var" in names, (
        "CppInquireStmt cannot carry the POS=/SIZE= targets")


# ── the lowering ─────────────────────────────────────────────────────────

def test_lowering_passes_pos_and_size_through():
    stmt = HirIoStmt(io_type="INQUIRE", unit="6",
                     pos_var="ipos", size_var="isz")
    out = _lower_inquire(stmt, "6", LowerContext(unit_name="gapsize"))
    assert out, "INQUIRE lowering produced nothing"
    iq = out[0]
    assert getattr(iq, "pos_var", "") == "ipos", (
        "POS= was not carried into CppInquireStmt")
    assert getattr(iq, "size_var", "") == "isz", (
        "SIZE= was not carried into CppInquireStmt")


def test_lowering_still_handles_the_specifiers_that_worked():
    """Control: EXIST=/OPENED= keep working."""
    stmt = HirIoStmt(io_type="INQUIRE", unit="6",
                     exist_var="ex", opened_var="op")
    iq = _lower_inquire(stmt, "6", LowerContext(unit_name="gapsize2"))[0]
    assert iq.exist_var == "ex" and iq.opened_var == "op"


# ── the emitter ──────────────────────────────────────────────────────────

def _emit_inquire(iq):
    from src.cpp_ir.emitter import _emit_inquire
    lines: list = []
    _emit_inquire(iq, lines, 1)
    return "\n".join(lines)


def test_emitter_renders_pos_and_size():
    cpp = _emit_inquire(CppInquireStmt(unit="6", pos_var="ipos",
                                       size_var="isz"))
    assert ".pos(ipos)" in cpp, f"POS= not emitted: {cpp}"
    assert ".size(isz)" in cpp, f"SIZE= not emitted: {cpp}"


def test_emitter_does_not_invent_pos_or_size():
    """Without the specifiers nothing may appear — these are queries, and an
    unconditional `.pos()` would write a variable the program never asked
    about."""
    cpp = _emit_inquire(CppInquireStmt(unit="6", exist_var="ex"))
    assert ".pos(" not in cpp and ".size(" not in cpp, cpp
