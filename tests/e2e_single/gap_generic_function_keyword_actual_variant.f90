! gap_generic_function_keyword_actual_variant — discriminating variant of
! gap_generic_function_keyword_actual.
!
! The base case proves only that a keyword actual's association is RECOVERED
! (its single query is 7*10 + int(2.0) = 72).  That number is also what the
! obvious PROXY fix produces: keep the assignment-shaped ``BinaryOp("=")``
! operand, give it the RHS's type so the H008 gate is satisfied, and let the
! existing POSITIONAL matcher compare the actuals in SOURCE order.  On the
! base case the proxy picks the WRONG specific — ``kv_real_int`` instead of
! ``kv_int_real`` — and still prints 72, because the base case's two values
! are symmetric through the two specifics:
!
!     kv_int_real(7, 2.0) = 7*10 + int(2.0) = 72
!     kv_real_int(2.0, 7) = int(2.0) + 7*10 = 72
!
! The variant removes the coincidence in two ways, so a source-order match
! cannot pass:
!
!   1. ASYMMETRIC values written in the reverse of the dummy order —
!      ``kv(r = 2.0, i = 3)``.  The rule (F2018 15.5.2.4: a keyword actual
!      binds to the dummy it NAMES) gives kv_int_real and 3*10 + 2 = 32; a
!      positional match gives kv_real_int and int(2.0) + 30 = 30.
!
!   2. MIXED positional + keyword — ``kv(5, r = 1.0)``.  Here the proxy has
!      nothing to infer a type from in the first place: the second operand is
!      not an assignment-shaped node once the association is dropped, so the
!      argument list is unresolvable and the unit never converts (H008).  A
!      reading that carries the association by NAME resolves i = 5
!      positionally and r = 1.0 by name -> kv_int_real -> 5*10 + 1 = 51.
!
!   3. The TYPE-BOUND expression spelling — ``n = o%add(b = 2, a = 1)``.
!      Abstracting only the generic-interface matcher leaves this whole path
!      positional: the parser records the member reference's arguments with
!      no association at all, so the call is emitted as ``add(o, 2, 1)`` and
!      prints 112 where the dummy order (a, b) requires 121.  A fix that
!      stopped at the generic interface would pass 1 and 2 and fail here.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL before the fix (H008 — no .cpp produced)

module gap_gfk_variant_mod
  implicit none
  private
  public :: kv, acc_t

  interface kv
     module procedure kv_int_real, kv_real_int
  end interface

  ! Dummy order (a, b); the call site below writes (b, a).
  type :: acc_t
    integer :: base = 0
  contains
    procedure :: add
  end type acc_t

contains

  integer function kv_int_real(i, r)
    integer, intent(in) :: i
    real, intent(in) :: r
    kv_int_real = i*10 + int(r)
  end function kv_int_real

  integer function kv_real_int(i, r)
    real, intent(in) :: i
    integer, intent(in) :: r
    kv_real_int = int(i) + r*10
  end function kv_real_int

  ! Self is the FIRST dummy (F2018 R447), so the written actuals are (a, b).
  integer function add(self, a, b)
    class(acc_t), intent(in) :: self
    integer, intent(in) :: a, b
    add = self%base + a + 10*b
  end function add

end module gap_gfk_variant_mod

program gap_generic_function_keyword_actual_variant
  use gap_gfk_variant_mod
  implicit none
  integer :: n, m, k
  type(acc_t) :: o

  ! All-keyword, written in the reverse of the dummy order.  The rule gives
  ! 32; matching the actuals positionally gives 30 — and its self-check below
  ! is what makes that difference visible.
  n = kv(r = 2.0, i = 3)

  ! Positional + keyword: only a by-NAME association can resolve this at all.
  m = kv(5, r = 1.0)

  ! Type-bound reference in its expression spelling: 100 + 1 + 10*2 = 121.
  ! A positional reading binds b = 2, a = 1 and gives 100 + 2 + 10 = 112.
  o%base = 100
  k = o%add(b = 2, a = 1)

  print '(A,I0,A,I0,A,I0)', 'n = ', n, ' m = ', m, ' k = ', k
  if (n /= 32) then
    print '(A)', 'FAIL: keyword actual did not bind to the dummy it names'
    stop 1
  end if
  if (m /= 51) then
    print '(A)', 'FAIL: positional+keyword association was not resolved'
    stop 1
  end if
  if (k /= 121) then
    print '(A)', 'FAIL: type-bound keyword actual was not associated by name'
    stop 1
  end if
  print '(A)', 'GAP_GENERIC_FUNCTION_KEYWORD_ACTUAL_VARIANT OK'
end program gap_generic_function_keyword_actual_variant
