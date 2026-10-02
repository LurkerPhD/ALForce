! `REAL(COMPLEX)` 取**分量**的 kind (F2018 16.9.163): REAL(COMPLEX*16) 必须是双精度,
! REAL(COMPLEX*8) 单精度 —— 两条一起放, 取错分量就看得出来。
      PROGRAM CXKIND
      DOUBLE PRECISION T8, R8
      COMPLEX*16 Z16
      REAL T4, R4
      COMPLEX*8 Z8
      T8 = 1.0D0 / 3.0D0
      T4 = 1.0E0 / 3.0E0
      Z16 = DCMPLX( T8, 0.0D0 )
      Z8  = CMPLX( T4, 0.0E0 )
      R8 = REAL( Z16 )
      R4 = REAL( Z8 )
      WRITE(*,'(F25.17)') R8
      WRITE(*,'(F25.17)') R4
      END
