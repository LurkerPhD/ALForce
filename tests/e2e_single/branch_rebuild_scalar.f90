program branch_rebuild_scalar
  implicit none
  integer, parameter :: k4 = 4
  integer, parameter :: step_val = 7
  integer(4) :: a, b
  real*8 :: r
  double precision :: d
  logical :: flag

  a = step_val * 3 - 2
  b = -a + 25
  r = 2.5d0
  d = r * 4.0d0 + 1.0d0
  flag = (a > b) .and. (.not. (b == 0))

  print *, a, b, flag
  write(*, *) a + b
  write(*, '(I4,1X,I4,1X,F6.2)') a, b, d
  stop
end program branch_rebuild_scalar
