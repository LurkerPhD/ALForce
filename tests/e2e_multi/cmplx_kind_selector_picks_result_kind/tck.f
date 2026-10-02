      SUBROUTINE TCK(R, S, ZR, ZI)
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      REAL(WP) :: R, S, ZR, ZI
      COMPLEX(KIND=WP) :: C
      C = CMPLX(R, S, KIND=WP)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
