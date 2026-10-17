! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / do_concurrent_local_init.f90
! Red: TIMEOUT -- cluster timeout
! Root cause (triage): TIMEOUT
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-fmax-errors=1" }
program do_concurrent_local_init
  implicit none
  integer :: i, arr(10), temp
  do concurrent (i = 1:10) local_init(temp)
    temp = i
    arr(i) = temp
  end do
  print *, arr
end program do_concurrent_local_init
