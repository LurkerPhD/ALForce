program branch_rebuild_combined_kind
  implicit none

#ifdef SIGN_A_POSITIVE
  integer, parameter :: a_sign = 1
#else
  integer, parameter :: a_sign = -1
#endif

#ifdef SIGN_B_POSITIVE
  integer, parameter :: b_sign = 1
#else
  integer, parameter :: b_sign = -1
#endif

  integer, parameter :: rk = 6 + 2 * a_sign * b_sign
  real(rk) :: value

  ! REAL(4) underflows this value to zero; REAL(8) retains it.
  value = 1.0e-46_8
  write(*, '(F12.1)') value * 1.0e50_8
end program branch_rebuild_combined_kind
