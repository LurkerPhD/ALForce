program branch_rebuild_scalar_arms
  implicit none
#ifdef USE_WIDE_ARM
  integer, parameter :: rk = 8
  integer, parameter :: bias = 400
  real(8) :: x
#else
  integer, parameter :: rk = 4
  integer, parameter :: bias = 100
  real(4) :: x
#endif
  integer(rk) :: acc
  double precision :: scale
  logical :: ok

  scale = 2.5d0
#ifdef EXTRA_STEP
  acc = bias + 25
  x = 12.5
#else
  acc = bias + 5
  x = 3.5
#endif
  ok = (acc > 200) .and. .true.
  print *, acc, ok
  write(*, '(I6,1X,F6.1)') acc, x + scale
end program branch_rebuild_scalar_arms
