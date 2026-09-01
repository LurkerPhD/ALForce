! gap_arpack_lanczos_mij_variant — discriminating variant for the generic
! SIGN intrinsic mapping.
! gap_arpack_lanczos_mij 的根因:  Fortran 的 SIGN 是通用内建, 结果类型跟随
! 操作数类型; 转译器把 SIGN 固定映射到 f2c::sign_real(单精度), 导致
! SIGN(REAL*8, REAL*8) 的操作数被截断为 float, 产生 1 ULP 级精度损失
! (ARPACK dstqrb 的 QR-shift 计算 SIGN(r,g), 特征向量 ULP 不同,
! MAXMIJ 位置翻转).
! 本变体把同一 QR-shift 表达式搬到一个独立小程序里 — 一个"只特判 dstqrb"
! 的代理修法在本案例上必然失败, 因为这里不经过 dstqrb.
! 同时覆盖 SIGN(REAL*4) / SIGN(INTEGER), 保证通用 SIGN 的其它类型路径
! 不被破坏.
!
! Fortran:   通过 (编译并运行, exit 0)
! deepf2c:   修复后 PASS — 生成 f2c::sign(r, g) 按操作数类型解析到
!            f2c::sign_double, 与 gfortran 逐位一致

      program main
      implicit none
      real*8  :: d, p, e, g, r, g2
      real*4  :: fs
      integer :: is

c     QR-shift 表达式 (与 ARPACK dstqrb 相同形态, 但独立于它):
c     g2 = d - p + e / (g + SIGN(r, g))   — SIGN 的两个实参都是 REAL*8
      d = 3.73222051843551128D+01
      p = 2.02102587577142572D+01
      e = 2.82740613414951092D+01
      g = -1.01616004955375594D-01
      r = 1.00514964680046082D+00
      g2 = d - p + (e / (g + sign(r, g)))
      write(*,'(A,ES26.17)') 'G2=', g2

c     SIGN(REAL*4): 结果类型 REAL*4 — 必须保持单精度语义
      fs = sign(3.5, -2.0)
      write(*,'(A,F8.3)') 'FS=', fs

c     SIGN(INTEGER): 结果类型 INTEGER — 必须保持整数语义
      is = sign(3, -2)
      write(*,'(A,I4)') 'IS=', is

      end
