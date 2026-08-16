C gap_contains_internal_call.f — 来源: benchmarks/MYSTRAN/Source/LK9/L92/GP_FORCE_BALANCE_PROC.f90
C 生产周期: GP_FORCE_BALANCE_PROC  失败: BUILD_FAIL
C
C 根本原因: CONTAINS 内部子程序 A 调用另一个内部子程序 B 时，
C   lowering 把 B 当作外部子程序生成 F2C_ABI_PROC(b)()（外部符号 b_），
C   而 B 实际是宿主函数内的局部 lambda → C++ 编译报
C   'b_' was not declared in this scope。
C   对应 GP_FORCE_BALANCE_PROC 中 OUTPUT2_WRITE_OGF 调用 WRITE_OGF3
C   产生的错误: 'write_ogf3_' was not declared in this scope。
C
C Fortran:   通过 (编译并运行, 输出 "B CALLED 1" / "B CALLED 2")
C deepf2c:   失败 (BUILD_FAIL — 生成的 C++ 中内部子程序互调被
C             当作外部调用, b_ 未声明)
      SUBROUTINE OUTER
      INTEGER :: N
      N = 1
      CALL A
      CONTAINS
      SUBROUTINE A
        CALL B
      END SUBROUTINE
      SUBROUTINE B
        PRINT *, 'B CALLED', N
      END SUBROUTINE
      END SUBROUTINE
      PROGRAM MAIN
      CALL OUTER
      END
