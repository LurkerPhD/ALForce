! gap_type_bound_generic_keyword_order_variant.f90 — the DISCRIMINATING
! variant of gap_type_bound_generic_keyword_order.f90.
!
! The parent case writes its keyword actuals in the REVERSE of the specific's
! dummy order (2 dummies), which a "reverse the actuals when keywords are
! present" fix, or an "ignore the keywords and compare by position" fix, can
! be made to pass.  This variant is written so that NO order-insensitive or
! name-agnostic rule can pass it:
!
!   * THREE dummies, so the association is a CYCLIC SHIFT — not the identity,
!     not a reversal, and not any sort of the keyword names;
!   * the generic names TWO specifics whose dummy types differ at exactly the
!     position the shift moves, so binding the actuals in the wrong order picks
!     the WRONG specific (or none) instead of merely reordering values;
!   * the callee writes each dummy's value somewhere the program prints, so a
!     call emitted in the wrong dummy order fails at RUN time as well as at
!     conversion time.
!
! Specific (module procedure) dummy order:  (k, x, s)
! Call site writes the actuals as:          s=, k=, x=      (cyclic shift)
! A rule that compares the actuals positionally sees (CHARACTER, INTEGER,
! INTEGER), which matches NEITHER specific, and a rule that only tries the
! reversed order sees (INTEGER, INTEGER, CHARACTER) — the right multiset in
! the right order only by accident of this call, which the second call site
! below (`k=, x=, s=`, already in dummy order) does not reproduce.
!
! A THIRD generic (`tick`) is bound to a specific that takes NOTHING but the
! passed object.  Its reference writes no actual at all, so the association is
! the degenerate one — no actuals, no dummies left after the passed object is
! stripped.  A fix that reports "cannot associate" for that shape (rather than
! the trivially-determined empty mapping) leaves the reference untyped and
! breaks every zero-argument type-bound generic, so this call site pins it.
!
! Fortran: PASS (compiles & runs; prints the self-check lines)
! alforce: FAIL before the keyword association is honoured (H008 — the member
!          access is left untyped and no .cpp is produced)

module gap_tbp_kw_order_variant_mod
  implicit none
  private
  public :: bag_t

  type :: bag_t
    integer :: n = 0
    integer :: ticks = 0
  contains
    procedure :: store_ii
    procedure :: store_ir
    procedure :: tick_once
    generic, public :: store => store_ii, store_ir
    generic, public :: tick => tick_once
  end type bag_t

contains

  ! Dummy order (k, x, s) = (INTEGER, INTEGER, CHARACTER).
  subroutine store_ii(self, k, x, s)
    class(bag_t), intent(inout) :: self
    integer, intent(in) :: k
    integer, intent(in) :: x
    character(len=*), intent(in) :: s

    self%n = k * 100 + x * 10 + len_trim(s)
  end subroutine store_ii

  ! The decoy specific: identical dummies except that x is REAL, so an actual
  ! association that lands the INTEGER x on this dummy cannot match it.
  subroutine store_ir(self, k, x, s)
    class(bag_t), intent(inout) :: self
    integer, intent(in) :: k
    real, intent(in) :: x
    character(len=*), intent(in) :: s

    self%n = -(k * 100 + int(x) * 10 + len_trim(s))
  end subroutine store_ir

  ! The passed object is this specific's ONLY dummy.
  subroutine tick_once(self)
    class(bag_t), intent(inout) :: self

    self%ticks = self%ticks + 1
  end subroutine tick_once

end module gap_tbp_kw_order_variant_mod

program gap_type_bound_generic_keyword_order_variant
  use gap_tbp_kw_order_variant_mod
  implicit none
  type(bag_t) :: b

  ! Cyclic shift: dummy order is (k, x, s), the call writes (s, k, x).
  call b%store(s='abc', k=2, x=7)
  if (b%n /= 273) stop 1
  print '(A,I0)', 'shifted  = ', b%n

  ! The same specific from a call already written in dummy order: the keyword
  ! association must place both spellings on the same dummies.
  call b%store(k=4, x=5, s='hello')
  if (b%n /= 455) stop 2
  print '(A,I0)', 'in-order = ', b%n

  ! Zero actuals against a generic whose specific has no dummy but the object.
  call b%tick()
  call b%tick()
  if (b%ticks /= 2) stop 3
  print '(A,I0)', 'ticks    = ', b%ticks

  print '(A)', 'GAP_TBP_GENERIC_KEYWORD_ORDER_VARIANT OK'
end program gap_type_bound_generic_keyword_order_variant
