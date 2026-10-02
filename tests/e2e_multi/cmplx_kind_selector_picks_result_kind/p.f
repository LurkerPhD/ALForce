! CMPLX 的 KIND 选择子 (关键字/位置/单操作数) 必须决定结果种类。
! DCMPLX 恒双精度; 无 KIND 的 CMPLX 保持单精度 —— 三条一起放, 差别才看得出来。
      PROGRAM P
      IMPLICIT NONE
      REAL(8) :: R, S, ZR, ZI
      EXTERNAL TCK, TCP, TCO, TCD, TCN
      R = 1.0D0 / 3.0D0
      S = 2.0D0 / 7.0D0
      CALL TCK(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      CALL TCP(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      CALL TCO(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      CALL TCD(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      CALL TCN(R, S, ZR, ZI)
      WRITE(*,'(2ES26.17)') ZR, ZI
      END
