! Reduced from prima/c/bobyqa_c.f90, callback termination flag.
program convert_flag
  use iso_c_binding, only: c_bool
  implicit none
  logical(c_bool) :: flag
  logical :: terminate
  flag = .true.
  terminate = logical(flag, kind(terminate))
  if (.not. terminate) stop 1
  print *, terminate
end program
