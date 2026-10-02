      SUBROUTINE TCN(R, S, ZR, ZI)
      IMPLICIT NONE
      REAL(4) :: R, S
      REAL(8) :: ZR, ZI
      COMPLEX :: C
      C = CMPLX(R, S)
      ZR = DBLE(REAL(C))
      ZI = DBLE(AIMAG(C))
      END
