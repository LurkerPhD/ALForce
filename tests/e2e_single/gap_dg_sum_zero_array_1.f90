! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / sum_zero_array_1.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘sum(f2c::array<int, 2>&, int)’
! ------------------------------------------------------------------------

! { dg-do run }
! PR 30321:  This used to segfault.
program xzero
  implicit none
  integer :: ii(1,0)
  logical :: ll(1,0)
  character (len=80) line
  ll = .true.
  write (unit=line, fmt="(I6)") sum(ii,dim=1)
  if (line /= " ") STOP 1
  write (unit=line, fmt="(I6)") sum(ii,dim=1,mask=ll)
  if (line /= " ") STOP 2
end program xzero
