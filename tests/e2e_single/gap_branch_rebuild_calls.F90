subroutine branch_target(a, b, res, *, *)
  implicit none
  integer, intent(inout) :: a(3)
  integer, intent(in) :: b
  integer, intent(out) :: res
  a(1) = a(1) + b
  res = a(1) + a(2) + a(3)
  if (b == 10) return 1
  if (b == 20) return 2
end subroutine branch_target

character(len=4) function cwrap(s)
  implicit none
  character(len=*), intent(in) :: s
  cwrap = s
end function cwrap

program gap_branch_rebuild_calls
  implicit none
  integer :: vec(6), res, code, k
  character(len=6) :: str
  character(len=4) :: cwrap
  integer :: sf
  sf(k) = k * 3 + 1
  vec = (/1, 2, 3, 4, 5, 6/)
  str = 'wxyz  '
  call branch_target( &
#ifdef USE_A
    vec(1:5:2), &
#else
    vec(2:6:2), &
#endif
#ifdef USE_B
    10, &
#else
    20, &
#endif
    res, *100, *200)
  code = 0
  goto 300
100 code = 1
  goto 300
200 code = 2
300 continue
  print *, res, code, vec, sf(4), trim(cwrap(trim(str)))
end program gap_branch_rebuild_calls
