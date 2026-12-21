"""Regression: ``OPEN(NEWUNIT=component)`` must parse into a SourceProgram.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/io/numpy/utils.f90:65
    ``open(newunit=reader%io, file=filename, form="unformatted", ...)``
  - build_tblite/pipeline.log (step3_parse worker pool):
    ``KeyError: 'parenthesized'`` from
    ``alforce/hir/source_program_builder.py:2986 _syntax_fields``

Observed failure:
  ``NEWUNIT=`` is not a declared ``IoStatement`` dataclass field, so the parser
  keeps its expression in ``owned_spec_exprs`` and writes the serialized
  ``MemberAccess`` dict (``ast_node_to_dict``) onto the node as
  ``newunit_var``.  ``_syntax_fields`` moves undeclared I/O attributes into
  ``dynamic_specifiers``, where the tagged dict reaches ``node_for`` instead of
  the native owned-expression slot.  For ``MemberAccess`` the dict branch of
  ``_syntax_fields`` appends the optional dynamic field ``parenthesized`` from
  ``SOURCE_AST_DYNAMIC_FIELD_REGISTRY`` and indexes ``raw['parenthesized']``
  unconditionally; ``ast_node_to_dict`` omits that runtime marker when the
  expression is not parenthesized, so the lookup raises ``KeyError``.

The parser must accept the component designator without crashing.
"""

from __future__ import annotations

from pathlib import Path

from tests.unit._helpers import parse_source_file

_SOURCE = """\
program gap_newunit_component_member_access
  implicit none
  type :: counter
    integer :: unit
  end type counter
  type(counter) :: handle
  open(newunit=handle%unit)
end program gap_newunit_component_member_access
"""


def test_newunit_component_specifier_parses(tmp_path: Path) -> None:
    src = tmp_path / "gap_newunit_component_member_access.f90"
    src.write_text(_SOURCE, encoding="utf-8")

    parsed = parse_source_file(src)

    assert parsed["status"] == "ok", parsed.get("errors")
