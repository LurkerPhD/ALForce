! gap_defined_operator_dotted_name_variant — the DISCRIMINATING variant for the
! dotted defined-operator fix.
!
! The parent case (gap_defined_operator_dotted_name) spells the operator
! `.myop.`, uses it once per statement, and only as a top-level right-hand
! side.  A fix can satisfy it while still being a proxy, in three ways this
! file is built to defeat:
!
!   1. KEYING ON THE NAME — hardcoding `.myop.`, or any fixed list of the
!      spellings the author happened to look at.  This file's operators are
!      `.join.` and `.twice.`, names that appear nowhere else in the suite.
!   2. IGNORING PRECEDENCE — treating a defined operator as a comparison or
!      as an arithmetic operator.  F2018 R1022 makes it `[expr
!      defined-binary-op] level-5-expr`: it binds LOOSER than every intrinsic
!      operator, so `a .join. b + c` is `a .join. (b + c)`, not
!      `(a .join. b) + c`.  The two readings print 105 and 302.  (A
!      non-parenthesised `a .join. b == 102` is an ERROR under that rule —
!      the operands would be INTEGER and LOGICAL — which is why the
!      condition below parenthesises the operator; verified against
!      gfortran.)
!   3. ONLY HANDLING A WHOLE RIGHT-HAND SIDE — the operator here also sits
!      inside a nested expression, and one case is the DEFINED UNARY form
!      `[defined-unary-op] primary` (F2018 R1002), which designates a
!      procedure with a single argument.
!
! NOT covered on purpose: the GLUED spelling `a.join.b`.  A dotted run glued
! to a name on both sides is the DEC structure-component chain (`r.a.b`),
! which no lexer can tell from an operator without types; alforce reads that
! writing as the member chain, and structure_record.f90 pins it.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   PASS on the root-cause fix; FAIL on each proxy above.

module gap_dotted_variant_mod
  implicit none

  interface operator(.join.)
    module procedure join_i
  end interface operator(.join.)

  interface operator(.twice.)
    module procedure twice_i
  end interface operator(.twice.)

contains

  integer function join_i(a, b) result(r)
    integer, intent(in) :: a, b
    r = a * 100 + b
  end function join_i

  integer function twice_i(a) result(r)
    integer, intent(in) :: a
    r = 2 * a
  end function twice_i

end module gap_dotted_variant_mod

program gap_defined_operator_dotted_name_variant
  use gap_dotted_variant_mod
  implicit none
  integer :: a, b, c, r
  a = 1
  b = 2
  c = 3
  r = a .join. b
  print '(A,I0)', 'a .join. b       = ', r
  r = a .join. b + c
  print '(A,I0)', 'a .join. b + c   = ', r
  r = .twice. a
  print '(A,I0)', '.twice. a        = ', r
  if (r == 2 .and. (a .join. b) == 102) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_dotted_name_variant
