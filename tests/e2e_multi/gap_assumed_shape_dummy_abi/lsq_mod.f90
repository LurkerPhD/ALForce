! gap_assumed_shape_dummy_abi — defining module, kept as native Fortran
! Source: benchmarks/MYSTRAN/Source/Modules/LSQ_MYSTRAN.f90 (AS274 least-squares,
! currently native Fortran in the mixed MYSTRAN build)
!
! The module procedures below take ASSUMED-SHAPE array dummies
!   REAL(8), DIMENSION(:) :: xrow / beta
! which gfortran passes by CFI descriptor.  When the converted caller
! (fit_data.f90 -> fit_data.cpp) passes xrow.data() + extent instead, the
! callee reads garbage past the data buffer and SIGSEGVs.
!
! This module is intentionally NOT converted (like LSQ_MYSTRAN in the real
! project): it is compiled natively into the mixed C++ executable.
      MODULE LSQ_MIN
      IMPLICIT NONE
      INTEGER, SAVE :: nobs, ncol
      REAL(8), SAVE :: d(10), rhs(10), r(45), sserr
      CONTAINS
      SUBROUTINE startup(nvar, fit_const)
      INTEGER, INTENT(IN) :: nvar
      LOGICAL, INTENT(IN) :: fit_const
      ncol = nvar + 1
      nobs = 0
      d = 0.0d0
      rhs = 0.0d0
      r = 0.0d0
      sserr = 0.0d0
      RETURN
      END SUBROUTINE startup
      SUBROUTINE includ(weight, xrow, yelem)
      REAL(8), INTENT(IN)  :: weight, yelem
      REAL(8), DIMENSION(:), INTENT(IN OUT) :: xrow
      INTEGER :: i
      nobs = nobs + 1
      DO i = 1, ncol
        d(i) = d(i) + weight * xrow(i) * xrow(i)
        rhs(i) = rhs(i) + weight * xrow(i) * yelem
      END DO
      sserr = sserr + weight * yelem * yelem
      RETURN
      END SUBROUTINE includ
      SUBROUTINE regcf(beta, nreq, ifault)
      INTEGER, INTENT(IN)  :: nreq
      INTEGER, INTENT(OUT) :: ifault
      REAL(8), DIMENSION(:), INTENT(OUT) :: beta
      INTEGER :: i
      ifault = 0
      DO i = 1, nreq
        beta(i) = rhs(i) / MAX(d(i), 1.0d-30)
      END DO
      RETURN
      END SUBROUTINE regcf
      END MODULE LSQ_MIN
