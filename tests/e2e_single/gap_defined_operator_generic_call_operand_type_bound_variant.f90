! gap_defined_operator_generic_call_operand_type_bound_variant — the same
! type-bound defined operator, but with an operand that makes the OBVIOUS
! proxy fix print the WRONG NUMBER instead of merely failing to build.
!
! The stem (``gap_defined_operator_generic_call_operand_type_bound``) reaches
! the assumed-shape CHARACTER array specific ``to_uni_v``, whose dummy
! ``character(len=*), dimension(:)`` crosses the ABI as a compiler array
! DESCRIPTOR plus the hidden element-LENGTH argument (gfortran:
! ``void f (struct array01_character(kind=1) & restrict s, integer(kind=8) _s)``).
! The obvious way to make that dummy stop failing to build is to give the
! view the descriptor binds a shape member answering SIZE from the one number
! already at hand — the element LENGTH the hidden argument carries.  That
! proxy compiles, and the stem cannot see it: the stem's operator answer
! depends on neither number.
!
! This variant observes BOTH, and makes them different and non-trivial:
!
!   character(len=4) :: v(3)   ->   SIZE(v) = 3,   LEN(v) = 4
!
! ``to_uni_v`` folds them into one value (``size*1000 + len`` = 3004) that the
! type-bound operator then compares against.  An implementation answering SIZE
! from the element length computes 4004, the operator answers .FALSE., and the
! program prints F where Fortran prints T — a DIFF, not a build failure.  Only
! reading the extent off the DESCRIPTOR (whose ``dim[0]`` carries the shape)
! answers both numbers.
!
! The operand is still a GENERIC call (``to_uni(v)``) whose SPECIFIC list has
! the SCALAR first, so "take the first specific" is defeated too, and the
! array actual must reach the array specific — the same defect family as the
! stem, not a second, unrelated test.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (CPP_BUILD_FAIL — no ``extent()`` on the
!            view, and the descriptor element type mismatched); PASS after it.

module gap_dop_generic_tb_variant_mod
  implicit none

  type, public :: jf
    private
    integer :: core = 7
  contains
    procedure, pass(me) :: has_tag
    generic, public :: operator(.hastag.) => has_tag
  end type jf

  ! A module-level GENERIC interface, exactly like the corpus's `to_unicode`.
  ! The SCALAR specific is listed first, so an operand that is really an array
  ! must be matched by the ACTUAL's type, not by list position.
  interface to_uni
    module procedure to_uni_s
    module procedure to_uni_v
  end interface

contains

  integer function to_uni_s(s) result(r)
    character(len=*), intent(in) :: s
    r = 100 + len(s)
  end function to_uni_s

  ! The assumed-shape CHARACTER array specific.  Its ELEMENT COUNT (3) and its
  ! ELEMENT LENGTH (4) are different numbers; folding both into the result is
  ! what makes a SIZE-from-LEN proxy observable.
  integer function to_uni_v(s) result(r)
    character(len=*), intent(in) :: s(:)
    r = size(s) * 1000 + len(s)
  end function to_uni_v

  function has_tag(tag, me) result(found)
    integer, intent(in) :: tag
    class(jf), intent(in) :: me
    logical :: found
    found = (me%core > 0) .and. (tag == 3004)
  end function has_tag

end module gap_dop_generic_tb_variant_mod

program gap_defined_operator_generic_call_operand_type_bound_variant
  use gap_dop_generic_tb_variant_mod
  implicit none
  type(jf) :: x
  character(len=4) :: v(3)
  logical :: b
  v = 'abcd'
  b = to_uni(v) .hastag. x   ! array actual → the assumed-shape specific
  print '(A,L1)', 'to_uni(v) .hastag. x = ', b
  if (b) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_generic_call_operand_type_bound_variant
