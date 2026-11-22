program branch_rebuild_control_flow
  implicit none
#ifdef HIGH_LIMIT
  integer, parameter :: n_lim = 8
#else
  integer, parameter :: n_lim = 5
#endif
#ifdef NEG_STEP
  integer :: step_val
#else
  integer :: step_val
#endif
  integer :: i, s, x, idx, k

  s = 0
#ifdef NEG_STEP
  step_val = -2
#else
  step_val = 2
#endif

  outer: do i = 1, n_lim
    if (i == 2) then
      cycle outer
    else if (i == 7) then
      exit outer
    else
      s = s + i
    end if
  end do outer

  do k = 1, n_lim, step_val
    s = s + k
  end do

  do 10 i = 6, 1, -2
    if (i == 4) goto 10
#ifdef NEG_STEP
    s = s + i
#else
    s = s + 2 * i
#endif
10 continue

  do while (s < 30)
    s = s + 5
  end do

  do
    s = s + 1
    if (s >= 31) exit
  end do

  select case (s)
  case (1, 2:30)
    x = 10
  case (31:40)
    x = 20
    write(*, '(A,1X,I6)') 'MID', s
  case (41:)
    x = 30
  case default
    x = -1
  end select

  select case (x)
  case (:15)
    idx = 1
  case (16:25)
    idx = 2
  case default
    idx = 3
  end select

  goto (100, 200, 300), idx
100 x = x + 1
  goto 400
200 x = x + 2
  goto 400
300 x = x + 3
400 continue

  if (x - 22) 510, 520, 530
510 s = s + 100
  goto 540
520 s = s + 200
  goto 540
530 s = s + 300
540 write(*, '(I6,1X,I6)') s, x
  return
end program branch_rebuild_control_flow
