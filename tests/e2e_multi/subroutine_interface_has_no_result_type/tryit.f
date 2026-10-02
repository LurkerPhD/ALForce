      SUBROUTINE TRYIT3(N, CB)
      IMPLICIT NONE
      INTEGER            N
      INTERFACE
        SUBROUTINE CBPT( X )
          REAL X
        END SUBROUTINE CBPT
      END INTERFACE
      PROCEDURE(CBPT) :: CB
      REAL               X
      X = REAL( N )
      CALL CB( X )
      END
