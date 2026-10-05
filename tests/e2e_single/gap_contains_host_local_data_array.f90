! gap_contains_host_local_data_array.f90 — discriminating variant of
! gap_contains_host_local_array.
!
! 判别意图: 原算例中打断宿主 prologue 声明段的是字符标量初始化赋值
! (name = "HELLO")。一个只针对该赋值的代理修法(例如把 CppStringLiteral
! 纳入 SAVE 冗余赋值移除)可以让原算例通过, 但本变体的 prologue 打断者
! 是字符数组 DATA 元素赋值 (a(1) = "HELL"), 代理修法无法移除它 ——
! 只有让 CONTAINS lambda 插入点识别整个 prologue 段(声明 + 外部存储
! 初始化/DATA 赋值)的根因修复才能通过。
!
! Fortran:   应通过 (编译并运行, 自检 PASS)
! alforce:   修复前编译失败 (DATA 赋值在宿主数组声明之前, lambda 引用
!            未声明变量)
      PROGRAM GAP_CONTAINS_HOST_LOCAL_DATA_ARRAY
      CHARACTER*4 A(2)
      INTEGER X(5)
      DATA A /'HELL', 'O!'/
      X(1) = 1
      CALL SHOW
      IF (A(1) == 'HELL' .AND. X(1) == 1) THEN
         PRINT *, 'PASS: gap_contains_host_local_data_array'
      END IF
      CONTAINS
      SUBROUTINE SHOW
        PRINT *, A(1), X(1)
      END SUBROUTINE SHOW
      END PROGRAM
