      SUBROUTINE PROBE( FLAG, M )
      IMPLICIT NONE
      LOGICAL            FLAG
      INTEGER            M
      IF( FLAG ) THEN
         M = M + 1
      ELSE
         M = M + 10
      END IF
      END
