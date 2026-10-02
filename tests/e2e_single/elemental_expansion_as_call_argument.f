      PROGRAM IDOARG
      INTEGER N
      PARAMETER ( N = 4 )
      REAL SX( N )
      INTEGER I
      DOUBLE PRECISION R, FSUM
      EXTERNAL FSUM
      DO 10 I = 1, N
         SX( I ) = I * I
   10 CONTINUE
*     SQRT of a whole array, passed as a CALL ARGUMENT.  The callee reads it
*     as an array, so the generator object must have been materialized first.
      R = FSUM( N, SQRT( SX ) )
      WRITE(*,'(F12.4)') R
      END

      DOUBLE PRECISION FUNCTION FSUM( N, A )
      INTEGER N
      REAL A( N )
      INTEGER I
      FSUM = 0.0D0
      DO 20 I = 1, N
         FSUM = FSUM + A( I )
   20 CONTINUE
      END
