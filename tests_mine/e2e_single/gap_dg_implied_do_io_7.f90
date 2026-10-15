! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / implied_do_io_7.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to ‘write(f2c::fstring<80>&,
! const char [10])’
! ------------------------------------------------------------------------

! { dg-do run }
! PR 100227 - this was falsely optimized, leading to nonsense  results.
! Original test case by "Mathieu".

program p
  implicit none
  integer, parameter :: nbmode = 3
  integer :: k
  real    :: mass(nbmode*2)
  character (len=80) :: line
  do k = 1, nbmode*2
     mass(k) = k
  end do
  write (unit=line,fmt='(*(F6.2))') (mass(k+k), k=1,nbmode)
  if (line /= '  2.00  4.00  6.00') stop 1
end program
