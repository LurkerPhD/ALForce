! gap_assumed_shape_dummy_abi — converted caller
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90 (current stem)
!
! Mirrors SURFACE_FIT: USE LSQ_MIN, then call STARTUP / INCLUD / REGCF with
! local 0-based arrays XROW / B.  deepf2c converts this file to fit_data.cpp
! which calls the (native Fortran) module procedures with raw data pointers
! plus extent ints instead of CFI descriptors -> SIGSEGV at runtime.
!
! deepf2c:   FAIL (C++ runtime error: SIGSEGV in __lsq_min_MOD_includ)
! Fortran:   PASS (all 4 configs compile + run, prints GAP_SELFCHECK_PASS)
      SUBROUTINE FIT_DATA ( NUM_FITS, NUM_COEFFS, XI, YI, WI, WO, IERR )
      USE LSQ_MIN
      IMPLICIT NONE
      INTEGER, INTENT(IN)  :: NUM_FITS, NUM_COEFFS
      REAL(8), INTENT(IN)  :: XI(NUM_FITS), YI(NUM_FITS), WI(NUM_FITS)
      REAL(8), INTENT(OUT) :: WO(NUM_FITS)
      INTEGER, INTENT(OUT) :: IERR
      INTEGER :: I, J
      REAL(8) :: WT
      REAL(8) :: XROW(0:NUM_COEFFS-1)
      REAL(8) :: B(0:NUM_COEFFS-1)
      IERR = 0
      CALL STARTUP (NUM_COEFFS-1, .TRUE.)
      WT = 1.0d0
      DO I=1,NUM_FITS
         DO J=1,NUM_COEFFS
            XROW(J-1) = XI(I)**(J-1)
         ENDDO
         CALL INCLUD ( WT, XROW, WI(I) )
      ENDDO
      CALL REGCF ( B, NUM_COEFFS, IERR )
      WO(1) = B(0)
      RETURN
      END
