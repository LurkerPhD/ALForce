"""OpenFAST FVW_VortexTools.f90 — trailing semicolon after MODULE PROCEDURE in INTERFACE.

Provenance:
  - benchmark/032-openfast/openfast/modules/aerodyn/src/FVW_VortexTools.f90:82-87
    (two consecutive generic ``interface`` blocks whose ``module procedure``
    statements end with ``; ! to switch between parallel and rec easily``)
  - build_openfast/pipeline.log:
    ``[parse] .../FVW_VortexTools.f90: unclosed INTERFACE cut_tree_segment at EOF``

Observed failure:
  The free-form lexer emits ``;`` as ``TokenKind.DELIMITER`` (not
  ``TokenKind.EOL``).  In ``src/alforce/parser/unit_kernel.py``,
  ``InterfacePhase.MOD_PROC_LIST`` only consumes ``::``, ``:``, and ``,`` as
  delimiters and transitions back to ``InterfacePhase.BODY_LOOP`` leaving
  ``;`` unconsumed.  ``InterfacePhase.BODY_LOOP`` only skips ``TokenKind.EOL``,
  so ``;`` falls through to ``UnitFrame(UnitPhase.PREFIX)``, which swallows
  the following ``end interface`` and fails at EOF with
  ``unclosed INTERFACE ... at EOF``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_SINGLE_INTERFACE_SOURCE = """\
module gap_iface_semi_single
   implicit none
   interface generic_a
      module procedure impl_a ; ! trailing semicolon before comment
   end interface
contains
   subroutine impl_a(x)
      integer, intent(inout) :: x
      x = x + 1
   end subroutine impl_a
end module gap_iface_semi_single
"""

_CONSECUTIVE_INTERFACES_SOURCE = """\
module gap_iface_semi_multi
   implicit none
   interface generic_a
      module procedure impl_a ; ! trailing semicolon before comment
   end interface
   interface generic_b
      module procedure impl_b ; ! trailing semicolon before comment
   end interface
contains
   subroutine impl_a(x)
      integer, intent(inout) :: x
      x = x + 1
   end subroutine impl_a
   subroutine impl_b(x)
      real, intent(inout) :: x
      x = x + 2.0
   end subroutine impl_b
end module gap_iface_semi_multi
"""


def _interface_summary(parsed: dict) -> list[tuple[str, list[str], list]]:
    modules = [u for u in parsed["units"] if u.get("__type__") == "Module"]
    assert len(modules) == 1
    return [
        (
            item["name"].lower(),
            [p.lower() for p in item.get("module_procedures", [])],
            item.get("nested", []),
        )
        for item in modules[0]["body"]
        if item.get("__type__") == "InterfaceBlock"
    ]


def test_interface_module_procedure_trailing_semicolon_single(tmp_path):
    src = tmp_path / "gap_iface_semi_single.f90"
    src.write_text(_SINGLE_INTERFACE_SOURCE)
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert _interface_summary(parsed) == [
        ("generic_a", ["impl_a"], []),
    ]


def test_interface_module_procedure_trailing_semicolon_consecutive(tmp_path):
    src = tmp_path / "gap_iface_semi_multi.f90"
    src.write_text(_CONSECUTIVE_INTERFACES_SOURCE)
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert _interface_summary(parsed) == [
        ("generic_a", ["impl_a"], []),
        ("generic_b", ["impl_b"], []),
    ]
