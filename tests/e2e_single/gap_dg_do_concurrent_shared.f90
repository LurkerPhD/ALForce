! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / do_concurrent_shared.f90
! Red: TIMEOUT -- cluster timeout
! Root cause (triage): TIMEOUT
! ------------------------------------------------------------------------

! { dg-do compile }
program do_concurrent_shared
  implicit none
  integer :: i, arr(10), sum
  sum = 0

  do concurrent (i = 1:10) shared(sum)
    arr(i) = i
    sum = sum + i
  end do

  print *, arr
  print *, "Sum:", sum
end program do_concurrent_shared