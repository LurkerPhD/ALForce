      SUBROUTINE TCO(R, S, ZR, ZI)
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = 8
      REAL(WP) :: R, S, ZR, ZI
      COMPLEX(KIND=WP) :: C
      S = R
      C = CMPLX(R, KIND=WP)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
