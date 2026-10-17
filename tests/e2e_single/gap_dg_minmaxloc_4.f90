! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / minmaxloc_4.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘sum(f2c::arr<float, 1>, int)’
! ------------------------------------------------------------------------

! { dg-do run }
! Test to make sure that PR 33354 remains fixed and doesn't regress
PROGRAM TST
  IMPLICIT NONE
  REAL :: A(1,3)
  A(:,1) = 10
  A(:,2) = 20
  A(:,3) = 30

  !WRITE(*,*) SUM(A(:,1:3),1)
  !WRITE(*,*) MINLOC(SUM(A(:,1:3),1),1)
  if (minloc(sum(a(:,1:3),1),1) .ne. 1) STOP 1
  if (maxloc(sum(a(:,1:3),1),1) .ne. 3) STOP 2

END PROGRAM TST
