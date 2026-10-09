! gap_defined_operator_generic_call_operand_variant — discriminating variant:
! the GENERIC's specific list is declared in the order that makes the obvious
! proxy fix produce a WRONG TYPE instead of merely failing.
!
! The defect under test is the same one as
! ``gap_defined_operator_generic_call_operand``: a defined operator whose
! operand is a reference to a GENERIC interface must be resolved only after
! that reference has been rewritten to the specific its actual's type picks
! out (F2018 15.5.2.4).  The proxy this variant is built to kill is "answer
! the generic operand's type by taking the FIRST specific the interface
! lists" — a temptation created by ``ExprTypeResolutionPass._call_type``
! being *able* to see ``ctx.interface_map[name]`` (the specific list) while
! it refuses to answer, because only the actual's type selects one.
!
! The proxy is invisible to ``gap_defined_operator_generic_call_operand``:
! there the INTEGER specific is listed first, so "take the first" and "take
! the one the actual picks" agree.  Here each generic lists the specific of
! the OTHER type first:
!
!   interface conv   -> conv_r (REAL) first, conv_i (INTEGER) second
!   operator(.myop.) -> myop_r (REAL) first, myop_i (INTEGER) second
!
! so an INTEGER actual (``conv(3)``) that is answered by the first entry
! yields a REAL operand, the operator then matches its REAL specific, and the
! program prints 7 where Fortran prints 34 — a DIFF, not a build failure.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (H008 — untyped HirBinaryOp, no .cpp); PASS
!            after it (both branches resolve through the actual's type).

module gap_dop_generic_operand_variant_mod
  implicit none

  ! Order matters: the OTHER type's specific is first in both lists.
  interface conv
    module procedure conv_r
    module procedure conv_i
  end interface

  interface operator(.myop.)
    module procedure myop_r
    module procedure myop_i
  end interface

contains

  real function conv_r(x) result(r)
    real, intent(in) :: x
    r = x
  end function conv_r

  integer function conv_i(x) result(r)
    integer, intent(in) :: x
    r = x
  end function conv_i

  real function myop_r(a, b) result(r)
    real, intent(in) :: a, b
    r = a + b
  end function myop_r

  integer function myop_i(a, b) result(r)
    integer, intent(in) :: a, b
    r = a * 10 + b
  end function myop_i

end module gap_dop_generic_operand_variant_mod

program gap_defined_operator_generic_call_operand_variant
  use gap_dop_generic_operand_variant_mod
  implicit none
  integer :: r
  real    :: s
  r = conv(3) .myop. 4          ! integer actual → conv_i → myop_i → 34
  s = conv(1.5) .myop. 2.25     ! real actual    → conv_r → myop_r → 3.75
  print '(A,I0)',   'int  conv(3) .myop. 4         = ', r
  print '(A,F5.2)', 'real conv(1.5) .myop. 2.25   = ', s
  if (r == 34 .and. abs(s - 3.75) < 1.0e-6) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_generic_call_operand_variant
