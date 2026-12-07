"""The MODULE-less PROCEDURE statement of an interface block (parser).

F2018 R1511 spells the procedure-stmt of a generic interface block with
``MODULE`` OPTIONAL::

    interface check
       procedure check_r4, check_r8      ! R1511 without MODULE
    end interface

Only the ``MODULE PROCEDURE`` spelling was recognized, so a block written
without it parsed to an ``InterfaceBlock`` whose ``procedures`` list was
EMPTY.  Nothing downstream can recover from that: ``TypeDeclPass`` registers
a generic name only when it has specifics, so ``interface_map`` never learned
``check``, ``GenericInterfaceResolvePass`` had nothing to resolve, and the
call site kept the generic's own spelling and emitted ``check_`` — a symbol
nothing defines, i.e. a link failure whose cause is a dropped parse.

The fixture is the gcc-15 shape that exposed it (``gfortran.dg/bessel_1.f90``,
``erfc_scaled_1.f90``, ``hypot_1.f90``, ``complex_intrinsic_5.f90``): a main
program whose generic interface lists its specifics by the bare statement,
with the specifics themselves in the program's CONTAINS.
"""

from alforce.lexer.lexer import tokenize
from alforce.parser.parser import FortranParser

BARE_PROCEDURE_SRC = """program test
  implicit none

  interface check
    procedure check_r4
    procedure check_r8
  end interface check

  real(kind=4) :: x4
  real(kind=8) :: x8

  x8 = 1.9_8 ; x4 = 1.9_4
  call check(x8, 1.9_8)
  call check(x4, 1.9_4)

contains
  subroutine check_r4 (a, b)
    real(kind=4), intent(in) :: a, b
    if (abs(a - b) > 1.e-5 * abs(b)) STOP 1
  end subroutine
  subroutine check_r8 (a, b)
    real(kind=8), intent(in) :: a, b
    if (abs(a - b) > 1.e-7 * abs(b)) STOP 2
  end subroutine
end program test
"""

# The optional ``::`` separator, and the comma-separated list of specifics
# F2018 C.10.3 allows — the two other spellings of the same statement.
SEPARATOR_AND_LIST_SRC = """program test
  implicit none

  interface check
    procedure :: check4, check8
  end interface check

  real(kind=4) :: x4
  real(kind=8) :: x8

  x8 = 1.9_8 ; x4 = 1.9_4
  call check(x8, 1.9_8)
  call check(x4, 1.9_4)

contains
  subroutine check4 (a, b)
    real(kind=4), intent(in) :: a, b
    if (abs(a - b) > 1.e-5 * abs(b)) STOP 1
  end subroutine
  subroutine check8 (a, b)
    real(kind=8), intent(in) :: a, b
    if (abs(a - b) > 1.e-7 * abs(b)) STOP 2
  end subroutine
end program test
"""


def _interface_blocks(src: str) -> list:
    """Every ``InterfaceBlock`` in the parse of *src*, at any depth."""
    units = FortranParser(tokenize(src, "t.f90", free_format=True)).parse()
    found: list = []

    def walk(node):
        if type(node).__name__ == "InterfaceBlock":
            found.append(node)
        for attr in ("body", "contains"):
            for item in getattr(node, attr, None) or []:
                walk(item)

    for unit in units:
        walk(unit)
    return found


def test_module_less_procedure_statement_records_its_specifics():
    blocks = _interface_blocks(BARE_PROCEDURE_SRC)
    assert len(blocks) == 1, "the interface block must survive parsing"
    assert blocks[0].name.lower() == "check"
    assert [p.lower() for p in blocks[0].procedures] == ["check_r4", "check_r8"]


def test_optional_separator_and_name_list_are_the_same_statement():
    blocks = _interface_blocks(SEPARATOR_AND_LIST_SRC)
    assert len(blocks) == 1
    assert [p.lower() for p in blocks[0].procedures] == ["check4", "check8"]
