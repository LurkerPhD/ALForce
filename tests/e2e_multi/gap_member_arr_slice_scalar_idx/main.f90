program gap_main
  implicit none
  integer :: n, idx, kmode
  n = 5
  idx = 2
  kmode = 3
  call gap_fill(n, idx, kmode)
end program gap_main
