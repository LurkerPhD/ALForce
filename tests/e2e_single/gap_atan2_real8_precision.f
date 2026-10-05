C gap_atan2_real8_precision.f — source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC4.f90
C Prod cycle: MITC4 (bisect)  Failure: DIFF
C   vic/10/NAS S30 MITC4+ corner stress order.bdf (4 diffs): principal
C   stress angle 90.00 vs -90.00.
C
C Root cause: -ATAN2(REAL*8, REAL*8) is lowered to f2c::atan2_real whose
C   parameters are f2c_real (float).  The double-precision arguments are
C   silently truncated to float, so MATL_AXES_ROTATE in MITC4.f90 comes
C   out as single-precision PI (3.1415927410125732) instead of
C   double-precision PI (3.1415926535897931).  The 8.7e-8 error then
C   propagates through T66/EM3/KE -> displacements -> SXY sign flip ->
C   principal stress angle 180-degree flip in the benchmark output.
C Fortran: passes (prints double-precision PI and OK)
C alforce: fails (prints single-precision PI and FAIL)
C
      PROGRAM GAPATAN
      IMPLICIT NONE
      REAL*8 A, B, X, PI
      A = -0.0D0
      B = -1.0D0
      X = -ATAN2(A, B)
      PI = 4.0D0*DATAN(1.0D0)
      PRINT *, X
      IF (X == PI) THEN
        PRINT *, 'OK'
      ELSE
        PRINT *, 'FAIL'
      ENDIF
      END
