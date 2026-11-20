program branch_rebuild_large_integer_division
  implicit none

  integer, parameter :: rk = &
      9007199254740993_8 / 1_8 - 9007199254740985_8 &
      + (-3_8 / 2_8) - (-2_8 / 2_8)
  real(rk) :: value

  ! REAL(4) underflows this value to zero; REAL(8) retains it.
  value = 1.0e-46_8
  write(*, '(F12.1)') value * 1.0e50_8
end program branch_rebuild_large_integer_division
