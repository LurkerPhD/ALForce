! gap_contains_host_local_array.f90 — 来源: benchmarks/MYSTRAN/Source/UTIL/MERGE_MAT_COLS_SSS.f90
! 生产周期: MERGE_MAT_COLS_SSS  失败: BUILD_FAIL
! Fortran:   通过 (编译并运行, 自检 PASS)
! deepf2c:   失败 (生成的 C++ 编译错误: 'x' was not declared in this scope)
!
! 根因: CONTAINS 内部子程序 (MERGE_MAT_COLS_SSS_DEB) 引用宿主例程的局部数组
!       (J_C_ROW/C_ROW)。lowering 把内部子程序 lambda 插入在宿主 body 开头
!       的连续 CppVarDecl 之后; 本文件里带初始化字符变量 (NAME='HELLO') 的
!       赋值语句 "name = "HELLO"" 打断了连续声明段, 使宿主局部数组 x 的声明
!       被推到 lambda 之后, lambda 内引用 x → C++ 编译报未声明。
      PROGRAM GAP_CONTAINS_HOST_LOCAL_ARRAY
      CHARACTER(LEN=10) :: NAME = 'HELLO'
      INTEGER X(5)
      X(1) = 1
      X(2) = 2
      CALL SHOW
      IF (X(1) == 1 .AND. X(2) == 2) THEN
         PRINT *, 'PASS: gap_contains_host_local_array'
      END IF
      CONTAINS
      SUBROUTINE SHOW
        PRINT *, X(1), X(2), NAME
      END SUBROUTINE SHOW
      END PROGRAM
