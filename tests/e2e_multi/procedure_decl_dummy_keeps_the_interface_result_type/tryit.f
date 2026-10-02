      SUBROUTINE TRYIT(N, SELECT, M)
      IMPLICIT NONE
      INTEGER            N, M
      INTERFACE
        LOGICAL FUNCTION PT(WR, WI)
          REAL WR, WI
        END FUNCTION PT
      END INTERFACE
      PROCEDURE(PT) :: SELECT
      REAL               WR, WI
      INTEGER            K
      M = 0
      DO 10 K = 1, N
         WR = REAL( K ) - REAL( N / 2 + 1 )
         WI = 0.0E0
         IF( SELECT( WR, WI ) )
     $      M = M + 1
   10 CONTINUE
      END
