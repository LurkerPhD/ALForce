"""Regression: parenthesized identifier in an LHS array section bound must parse.

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/periodic.f90
    (build_dftbplus/origin_release/build/src/dftbp/dftb/periodic.f90:363,
    subroutine ``getHelicalPoints``):
    ``cellVec(1,(ii-1)*(maxCells+1)+1:(ii)*(maxCells+1)) = cellVec(1,:maxCells+1)``
  - build_dftbplus/pipeline.log:
    ``[parse] AST dataclass Identifier has unregistered dynamic fields: ['parenthesized']``

Observed failure:
  ``src/alforce/hir/source_program_builder.py:3015 _syntax_fields`` rejects
  legacy AST dataclass ``Identifier`` instances carrying the dynamic
  ``parenthesized=True`` marker because ``SourceSyntaxClass.IDENTIFIER`` is
  absent from ``SOURCE_AST_DYNAMIC_FIELD_REGISTRY`` in
  ``src/alforce/hir/source_model.py:379-385``.

  When a parenthesized identifier appears inside an assignment target's array
  section subscript (lower bound, upper bound, or stride — either standalone
  ``(i)`` or as an operand such as ``(i)*2``), parsing lowers the subscript
  through the legacy AST dataclass ``Identifier`` node with
  ``parenthesized=True``, triggering the ``ValueError``.

The parser must accept parenthesized identifiers in LHS array section bounds
without crashing.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit._helpers import parse_source_file

_SECTION_UPPER_SOURCE = """\
program gap_paren_ident_section_bound
  implicit none
  integer :: a(4), i
  a = 0
  i = 2
  a(1:(i)) = 7
  print *, a(1), a(2)
end program gap_paren_ident_section_bound
"""

_SECTION_BINOP_SOURCE = """\
program gap_paren_ident_section_bound_binop
  implicit none
  integer :: a(6), i, n
  a = 0
  i = 2
  n = 2
  a(1:(i)*(n+1)) = 7
  print *, a(1), a(6)
end program gap_paren_ident_section_bound_binop
"""


def test_paren_ident_in_lhs_section_bound_parses(tmp_path: Path) -> None:
    src = tmp_path / "gap_paren_ident_section_bound.f90"
    src.write_text(_SECTION_UPPER_SOURCE, encoding="utf-8")

    parsed = parse_source_file(src)

    assert parsed["status"] == "ok", parsed.get("errors")


def test_paren_ident_in_lhs_section_binop_parses(tmp_path: Path) -> None:
    src = tmp_path / "gap_paren_ident_section_bound_binop.f90"
    src.write_text(_SECTION_BINOP_SOURCE, encoding="utf-8")

    parsed = parse_source_file(src)

    assert parsed["status"] == "ok", parsed.get("errors")
