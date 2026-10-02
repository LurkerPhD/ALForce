      SUBROUTINE TRYIT(N, JKU, M)
      IMPLICIT NONE
      INTEGER            N, JKU, M
      INTEGER            JR
      EXTERNAL           PROBE
      M = 0
      DO 10 JR = 0, N - 1
         CALL PROBE( JR + JKU .LT. N, M )
   10 CONTINUE
      END
      SUBROUTINE TRYIT2(M)
      IMPLICIT NONE
      INTEGER            M
      EXTERNAL           PROBE
      M = 0
      CALL PROBE( .TRUE., M )
      CALL PROBE( .FALSE., M )
      END
      SUBROUTINE TRYIT3(M)
      IMPLICIT NONE
      INTEGER            M
      LOGICAL            LV
      EXTERNAL           PROBE
      M = 0
      LV = .FALSE.
      CALL PROBE( LV, M )
      LV = .TRUE.
      CALL PROBE( LV, M )
      END
