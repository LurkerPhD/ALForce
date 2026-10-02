      SUBROUTINE TCD(R, S, ZR, ZI)
      IMPLICIT NONE
      REAL(8) :: R, S, ZR, ZI
      COMPLEX(8) :: C
      C = DCMPLX(R, S)
      ZR = DBLE(C)
      ZI = DIMAG(C)
      END
