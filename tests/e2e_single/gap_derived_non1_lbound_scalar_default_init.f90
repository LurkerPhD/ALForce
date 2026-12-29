! gap_derived_non1_lbound_scalar_default_init.f90
! Issue #28 (P2-4): Derived-type array component with a scalar default
! initializer whose shape falls back from inline ``farrs`` storage to
! ``f2c::array`` (e.g., mixed positive non-1 lower bound + zero-length
! dimension) reaches ``src/alforce/cpp_ir/_emit_header.py:474-482``, which
! omitted ``lower_bounds`` and reset every dimension's lower bound to 1.
!
! F2018 16.9.109 / 16.9.196:
!   - A positive-extent dimension ``-2:3`` has LBOUND = -2, UBOUND = 3.
!   - A zero-extent dimension ``5:3`` has LBOUND = 1, UBOUND = 0.
program gap_derived_non1_lbound_scalar_default_init
  implicit none
  type :: mixed_t
    integer :: a(-2:3, 5:3) = 7
    integer :: b(-2:3, -1:1) = 9
    integer :: c(5:3) = 11
  end type mixed_t

  type(mixed_t) :: x

  print '(a,4i4)', 'a_bounds=', lbound(x%a, 1), ubound(x%a, 1), lbound(x%a, 2), ubound(x%a, 2)
  print '(a,4i4)', 'b_bounds=', lbound(x%b, 1), ubound(x%b, 1), lbound(x%b, 2), ubound(x%b, 2)
  print '(a,2i4)', 'c_bounds=', lbound(x%c, 1), ubound(x%c, 1)
  print '(a,2i4)', 'b_vals=', x%b(-2, -1), x%b(3, 1)

  if (lbound(x%a, 1) /= -2 .or. ubound(x%a, 1) /= 3) stop 1
  if (lbound(x%a, 2) /= 1  .or. ubound(x%a, 2) /= 0) stop 2
  if (size(x%a) /= 0) stop 3
  if (lbound(x%b, 1) /= -2 .or. ubound(x%b, 1) /= 3) stop 4
  if (lbound(x%b, 2) /= -1 .or. ubound(x%b, 2) /= 1) stop 5
  if (any(x%b /= 9)) stop 6
  if (lbound(x%c, 1) /= 1  .or. ubound(x%c, 1) /= 0) stop 7
end program gap_derived_non1_lbound_scalar_default_init
