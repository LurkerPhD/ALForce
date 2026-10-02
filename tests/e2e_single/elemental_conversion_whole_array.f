      PROGRAM ELTCAST
      INTEGER N
      PARAMETER ( N = 4 )
      REAL SX( N )
      DOUBLE PRECISION DX( N )
      INTEGER I
      DOUBLE PRECISION R
      DOUBLE PRECISION DSUMR, DSUMD
      EXTERNAL DSUMR, DSUMD
      DO 10 I = 1, N
         SX( I ) = I
         DX( I ) = 10 * I
   10 CONTINUE
*     REAL/DBLE of a whole array, passed as a CALL ARGUMENT - the shape
*     dblat1.f:781 uses (DSDOT(N, REAL(SX), INCX, ...)).  The callee takes
*     the array, so a one-element-only expansion gives a wrong answer.
*     Two callees so each conversion lands on a dummy of its own width
*     (Fortran rejects passing a REAL(8) array to a REAL(4) dummy).
      R = DSUMR( N, REAL( SX ) )
      R = R + DSUMD( N, DBLE( SX ) )
*     ... and the narrowing direction, REAL of a DOUBLE array.
      R = R + DSUMR( N, REAL( DX ) )
*     A scalar ELEMENT on the same footing stays scalar (the control case
*     that must not be affected by the array path).
      R = R + REAL( DX( 1 ) )
      WRITE(*,'(F12.4)') R
      END

      DOUBLE PRECISION FUNCTION DSUMR( N, A )
      INTEGER N
      REAL A( N )
      INTEGER I
      DSUMR = 0.0D0
      DO 20 I = 1, N
         DSUMR = DSUMR + A( I )
   20 CONTINUE
      END

      DOUBLE PRECISION FUNCTION DSUMD( N, A )
      INTEGER N
      DOUBLE PRECISION A( N )
      INTEGER I
      DSUMD = 0.0D0
      DO 30 I = 1, N
         DSUMD = DSUMD + A( I )
   30 CONTINUE
      END
