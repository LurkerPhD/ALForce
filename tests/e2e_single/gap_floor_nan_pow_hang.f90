PROGRAM gap_floor_nan_pow_hang
  IMPLICIT NONE
  REAL(8) :: V, AV, M
  REAL(8) :: X
  INTEGER :: E10

  ! Produce NaN at runtime (gfortran/ifort default: no runtime checks).
  X = -1.0D0
  V = SQRT(X)
  AV = ABS(V)

  ! Core of FMT_ES14_6 (INTEGER(LONG) :: E10; LONG follows the default
  ! integer kind): under gfortran FLOOR(LOG10(NaN)) converts to the largest
  ! integer (and under ifort to the smallest), and in both compilers
  ! 10.0D0**(-E10) is computed safely so the |E10| >= 100 fallback branch is
  ! reached and the routine returns.  deepf2c lowers FLOOR to
  ! static_cast<int>(std::floor(x)), which yields the minimum integer for NaN;
  ! -(INT_MIN) overflows back to INT_MIN and the generated binary-
  ! exponentiation loop (while (n) { x=x*x; n >>= 1; }) never terminates ->
  ! the converted program hangs forever.
  E10 = FLOOR(LOG10(AV))
  M   = AV * (10.0D0 ** (-E10))

  IF ((E10 >= 100) .OR. (E10 <= -100)) THEN
     PRINT *, 'fallback reached: E10 =', E10
     PRINT *, 'PASS: NaN handled via fallback, no hang in Fortran'
  ELSE
     PRINT *, 'E10 =', E10, 'M =', M
     PRINT *, 'FAIL: expected the |E10|>=100 fallback branch'
  ENDIF

END PROGRAM gap_floor_nan_pow_hang
