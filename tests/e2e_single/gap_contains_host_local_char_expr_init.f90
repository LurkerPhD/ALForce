! gap_contains_host_local_char_expr_init.f90 — discriminating variant of
! gap_contains_host_local_array.
!
! 判别意图: 原算例中打断宿主 prologue 声明段的是字符标量字面量初始化
! 赋值 (name = "HELLO")。一个只针对该字面量形态的代理修法(例如把
! CppStringLiteral 纳入 SAVE 冗余赋值移除)可以让原算例通过, 但本变体
! 的打断者是算术表达式初始化赋值 (x = 1.0f / 3.0f, rhs 是
! CppBinaryOp), 代理修法无法移除它 —— 只有让 CONTAINS lambda 插入点
! 识别整个 prologue 段(声明 + 外部存储初始化赋值, 无论右值形态)的
! 根因修复才能通过。
!
! Fortran:   应通过 (编译并运行, 自检 PASS)
! alforce:   修复前编译失败 (初始化赋值在宿主数组声明之前, lambda
!            引用未声明变量)
      PROGRAM GAP_CONTAINS_HOST_LOCAL_CHAR_EXPR_INIT
      REAL :: X = 1.0 / 3.0
      INTEGER A(5)
      A(1) = 1
      CALL SHOW
      IF (A(1) == 1 .AND. X > 0.3) THEN
         PRINT *, 'PASS: gap_contains_host_local_char_expr_init'
      END IF
      CONTAINS
      SUBROUTINE SHOW
        PRINT *, A(1), X
      END SUBROUTINE SHOW
      END PROGRAM
