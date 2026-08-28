C gap_atan2_real8_precision_variant.f — discriminating variant of
C gap_atan2_real8_precision.f (source: benchmarks/MYSTRAN/Source/EMG/EMG4/
C MITC4.f90 MATL_AXES_ROTATE principal-stress-angle 180-degree flip).
C
C Parent gap: generic ATAN2 with REAL*8 args was lowered to f2c::atan2_real
C (float), truncating double precision.  A proxy "fix" that maps ALL generic
C ATAN2 to the double-specific version (or branches on argument type in
C lowering) would pass the parent test but must fail here: Fortran generic
C ATAN2(REAL(k) Y, REAL(k) X) -> REAL(k) (F2018 16.9.13) computes at the
C ARGUMENT kind, so a REAL*4 call promoted to REAL*8 must NOT equal the
C direct REAL*8 computation.
C Fortran: prints R8X (double atan2) and R4X (float atan2 promoted to
C double) — they differ; prints OK.
C Proxy all-double fix: R4X == R8X → prints FAIL.
      PROGRAM GAPATANV
      IMPLICIT NONE
      REAL*8 R8A, R8B, R8X, R4X
      REAL R4A, R4B
      R8A = 2.0D0
      R8B = 1.0D0
      R4A = 2.0
      R4B = 1.0
      R8X = ATAN2(R8A, R8B)
      R4X = DBLE(ATAN2(R4A, R4B))
      PRINT *, R8X
      PRINT *, R4X
      IF (R8X /= R4X) THEN
        PRINT *, 'OK'
      ELSE
        PRINT *, 'FAIL'
      ENDIF
      END
