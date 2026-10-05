! NEEDS_FNO_AUTOMATIC
! gap_save_reseed_after_lowering_companion.f90 — source pattern:
! benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_MAT8.f90 (MYSTRAN all-C++ build)
!
! 生产周期: BD_MAT8  失败: BUILD_FAIL (baseline)
! Fortran (-fno-automatic): 通过, COUNTER 依次为 6, 7, 8 (SAVE 递增)
! alforce: 生成的 C++ 编译错误 'e1'/'e2'/'nu12' was not declared in this
!          scope —— CONTAINS lambda 被插到了宿主局部声明之前。
!
! 根因链 (两个既有缺陷叠加, 本算例同时覆盖):
!   1. 声明伴随语句 (deferred-length CHARACTER 的 `resize` 伴随调用)
!      在 SAVE 冗余赋值去重里被当作"可能写任意变量的语句", 把 written
!      集合填成全体 SAVE 名字, 于是所有入口重赋值都不再去重。
!      —— 这是 SAVE 语义缺陷: 每次进入过程都把 SAVE 变量重设回初值,
!      所以 COUNTER 不会递增。
!   2. 这些残留的重赋值 (SUBROUTINE 名自赋值 / 计数初值) 被 CONTAINS
!      lambda 的插入点扫描当作"第一条可执行语句", 插入点因此落在宿主
!      局部声明 (E1/E2/NU12 / 本算例的 LATER) 之前 → C++ 编译失败。
!
! 判别: 只有"伴随语句不污染去重 + 前导段初始化赋值不停下扫描"的根因
! 修复才能让本算例既输出 6/7/8 又编译通过。
      SUBROUTINE GAP_RESEED_AFTER_COMPANION(N)
      IMPLICIT NONE
      INTEGER :: N
      CHARACTER(LEN=N) :: NAME
      INTEGER :: COUNTER = 5
      REAL :: SCALE
      INTEGER :: LATER(3)
      SCALE = 2.5
      LATER(1) = 7
      COUNTER = COUNTER + 1
      CALL SHOW
      CONTAINS
      SUBROUTINE SHOW
        WRITE(*,*) 'COUNTER =', COUNTER
        WRITE(*,*) 'SCALE   =', SCALE
        WRITE(*,*) 'LATER   =', LATER(1)
      END SUBROUTINE SHOW
      END SUBROUTINE GAP_RESEED_AFTER_COMPANION

      PROGRAM GAP_SAVE_RESEED_AFTER_LOWERING_COMPANION
      CALL GAP_RESEED_AFTER_COMPANION(5)
      CALL GAP_RESEED_AFTER_COMPANION(5)
      CALL GAP_RESEED_AFTER_COMPANION(5)
      END PROGRAM
