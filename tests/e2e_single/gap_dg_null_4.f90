! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / null_4.f90
! Red: LINK_FAIL -- cluster same-file-unit-not-emitted
! Root cause (triage): g++ link rc=1 (undefined: null_)
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/42936
!
! Contributed by Mat Cross
!
PROGRAM PASSES_NULL
  CALL SUB(NULL())
CONTAINS
  SUBROUTINE SUB(I)
    INTEGER, POINTER :: I(:,:,:)
    IF (ASSOCIATED (I)) STOP 1
  END SUBROUTINE SUB
END PROGRAM PASSES_NULL
