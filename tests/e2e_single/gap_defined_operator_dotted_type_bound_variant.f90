! gap_defined_operator_dotted_type_bound_variant — the DISCRIMINATING
! variant for the type-bound dotted-operator fix.
!
! The parent case (gap_defined_operator_dotted_type_bound) declares ONE
! generic operator with ONE specific, used once, as a whole right-hand side.
! A fix can satisfy it while still being a proxy, in three ways this file is
! built to defeat:
!
!   1. TAKING THE ONLY SPECIFIC — skipping the operand-type match because a
!      generic with a single specific leaves no choice.  Here `.tagged.` has
!      TWO specifics (a LOGICAL-returning INTEGER-by-object procedure and an
!      INTEGER-returning object-by-INTEGER one) that are told apart ONLY by
!      the order the operands' types occupy the callee's dummies, so a fix
!      that ignores them picks the wrong procedure and either fails to
!      compile or prints 12 where 13 is due.
!   2. KEYING ON THE NAME — hardcoding `.hastag.`/`.in.`, or any fixed list
!      of the spellings the author happened to look at.  This file's operator
!      is `.tagged.`, a name that appears nowhere else in the suite.
!   3. ONLY HANDLING A WHOLE RIGHT-HAND SIDE — the operator also sits inside
!      a nested expression (``1 + (b .tagged. 5)``), and its two spellings
!      write the OBJECT on OPPOSITE SIDES, so a fix that assumes the object
!      is the right operand gets the first one wrong.
!
! The FORTRAN and alforce spellings must both be delimited (`` .tagged. ``)
! for the lexer to read the run as an operator rather than a component
! chain: a dotted run glued to its neighbours on both sides stays the DEC
! structure-component separator, which structure_record.f90 pins.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   PASS on the root-cause fix; FAIL on each proxy above.

module gap_dotted_tbv_mod
  implicit none

  type, public :: box
    integer :: n = 7
  contains
    procedure, pass(me) :: over
    procedure, pass(me) :: plus_n
    generic, public :: operator(.tagged.) => over, plus_n
  end type box

contains

  logical function over(v, me) result(f)
    integer, intent(in) :: v
    class(box), intent(in) :: me
    f = (v > me%n)
  end function over

  integer function plus_n(me, k) result(r)
    class(box), intent(in) :: me
    integer, intent(in) :: k
    r = me%n + k
  end function plus_n

end module gap_dotted_tbv_mod

program gap_defined_operator_dotted_type_bound_variant
  use gap_dotted_tbv_mod
  implicit none
  type(box) :: b
  logical :: f
  integer :: r
  f = 9 .tagged. b
  print '(A,L1)', '9 .tagged. b        = ', f
  r = b .tagged. 5
  print '(A,I0)', 'b .tagged. 5        = ', r
  r = 1 + (b .tagged. 5)
  print '(A,I0)', '1 + (b .tagged. 5)  = ', r
  if (f .and. r == 13) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_defined_operator_dotted_type_bound_variant
