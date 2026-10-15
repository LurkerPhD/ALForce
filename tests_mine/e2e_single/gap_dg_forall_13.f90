! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / forall_13.f90
! Red: DIFF -- cluster behaviour-diff
! Root cause (triage): exit 1 vs reference 0
! ------------------------------------------------------------------------

! { dg-do run }
! Tests the fix for PR33686, in which dependencies were not
! correctly handled for the assignments below.
!
! Contributed by Dick Hendrickson on comp.lang.fortran,
! " Most elegant syntax for inverting a permutation?" 20071006
!
! Test the fix for PR36091 as well...
! { dg-options "-fbounds-check" }
!
  integer :: p(4) = (/2,4,1,3/)
  forall (i = 1:4) p(p(i)) = i                ! This was the original
  if (any (p .ne. (/3,1,4,2/))) STOP 1

  forall (i = 1:4) p(5 - p(i)) = p(5 - i)     ! This is a more complicated version
  if (any (p .ne. (/1,2,3,4/))) STOP 2
end
