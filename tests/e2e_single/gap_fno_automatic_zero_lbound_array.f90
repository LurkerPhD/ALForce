! gap_fno_automatic_zero_lbound_array — SURFACE_FIT 触发的最小复现
!
! MYSTRAN 的 UTIL/SURFACE_FIT.f90 声明了编译期大小的 0 下界局部数组
!   REAL(DOUBLE) :: B(0:MAX_COEFFS-1)     ! MAX_COEFFS = 6 (PARAMETER)
!   REAL(DOUBLE) :: XROW(0:MAX_COEFFS-1)
! 并把 XROW 传给 LSQ_MYSTRAN 的 INCLUD(形参 assumed-shape XROW(:))。
!
! 在 --fno-automatic(隐式 SAVE)下 alforce 把编译期大小的局部数组提升为
! 文件作用域 static,而该 static 化路径丢失了对 0 下界数组的
! set_lbound(0, 0) 生成(对比:函数局部路径会生成;纯 PARAMETER 名上界如
! EIGEN_VAL_APPROX(0:MXITERI) 也会生成)。结果:
!   * B(0) 的读写落到 runtime 的负索引共享 sink(不进数组存储)
!   * 数组经 .data() 传给子程序(如本测试的 SUMB、SURFACE_FIT 的 INCLUD)
!     时,存储内容整体错位:第 0 个元素丢失、整体左移
!
! 本测试:SUBROUTINE FIT 里 B(0:MAX_COEFFS-1) 填 B(0)=100、B(1..5)=1..5,
! 整体求和后传 SUMB。
!   Fortran:  SUMB 收到 [100,1,2,3,4,5] → S = 115
!   alforce:  B(0)=100 落入 sink,B(1..5) 落存储[0..4],存储[5] 未写,
!             SUMB 收到 [1,2,3,4,5,0] → S = 15   → DIFF (远超 5% rtol)
!
! Fortran: PASS (输出 115)
! alforce: FAIL (DIFF: 输出 15)
! NEEDS_FNO_AUTOMATIC
      PROGRAM MAIN
      IMPLICIT NONE
      REAL :: OUT(1)
      CALL FIT(OUT)
      WRITE(*,*) OUT(1)
      END PROGRAM MAIN

      SUBROUTINE FIT ( YOUT )
      INTEGER, PARAMETER :: MAX_COEFFS = 6
      INTEGER :: I
      REAL :: B(0:MAX_COEFFS-1)
      REAL :: YOUT(1)
      B(0) = 100.0
      DO I = 1, MAX_COEFFS-1
         B(I) = I
      ENDDO
      CALL SUMB ( B, MAX_COEFFS, YOUT(1) )
      END SUBROUTINE FIT

      SUBROUTINE SUMB ( X, N, S )
      INTEGER :: N, K
      REAL :: X(N)
      REAL :: S
      S = 0.0
      DO K = 1, N
         S = S + X(K)
      ENDDO
      END SUBROUTINE SUMB
