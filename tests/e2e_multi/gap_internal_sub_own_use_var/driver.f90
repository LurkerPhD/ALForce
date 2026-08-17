! gap_internal_sub_own_use_var — native Fortran entry point.  Initializes the
! module variable, calls the converted subroutine, and prints results so the
! Fortran reference output is self-checking.
program driver
  use gap_iuse_mod, only: marker, wrt_flag
  implicit none
  call gap_iuse()
  write(6, '(a,i3)') 'marker=', marker
  write(6, '(a,2i3)') 'flags=', wrt_flag(1), wrt_flag(2)
end program driver
