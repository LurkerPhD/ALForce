! gap_contains_host_local_common.f90 — discriminating variant of
! gap_contains_host_local_array.
!
! 判别意图: 原算例中打断宿主 prologue 声明段的是"字符初始化赋值"
! (name = "HELLO", 来自 CHARACTER(LEN=10) :: NAME = 'HELLO')。一个
! 只针对该赋值打补丁的代理修法(例如把 CppStringLiteral 纳入冗余赋值
! 移除)可以让原算例通过, 但本变体用 COMMON 绑定语句(CppF2CCommonBind)
! 打断声明段 —— 代理修法对此无能为力, 只有让 CONTAINS lambda 插入点
! 识别整个 prologue 段(声明 + COMMON bind + 外部存储初始化赋值)的
! 根因修复才能通过。
!
! Fortran:   应通过 (编译并运行, 自检 PASS)
! deepf2c:   修复前编译失败 (COMMON 绑定别名在 lambda 之后才声明)
      PROGRAM GAP_CONTAINS_HOST_LOCAL_COMMON
      COMMON /BLK/ C(2)
      INTEGER X(5)
      X(1) = 1
      C(1) = 11
      CALL SHOW
      IF (X(1) == 1 .AND. C(1) == 11) THEN
         PRINT *, 'PASS: gap_contains_host_local_common'
      END IF
      CONTAINS
      SUBROUTINE SHOW
        PRINT *, X(1), C(1)
      END SUBROUTINE SHOW
      END PROGRAM
