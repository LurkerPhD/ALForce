C     gap_char_param_global_ref — 来源: benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
C     生产周期: EIG_LANCZOS_ARPACK_ADAPTIVE  失败: BUILD_FAIL
C
C     根因: alforce 跨文件分析将多个文件中同名的局部常量
C           CHARACTER, PARAMETER :: CR13 = CHAR(13)
C     合并为一个全局符号 cr13: 只有字母序靠前的文件生成定义
C     ("f2c::fstring<1> cr13 = static_cast<char>(13);"),
C     其余文件只生成 extern 引用 (b.h 中 "extern f2c::fstring<1> cr13;"),
C     .cpp 中引用 cr13 但无定义。
C     当链接集合不含"定义方"文件时 (本案例: 只链接 bb_uses.cpp,
C     生产中: bisect 子集不含 GRID_PROC.cpp), 链接报
C       undefined reference to `cr13'
C
C     Fortran:   通过 (编译并运行, 输出 B_OK)
C     alforce:   失败 (BUILD_FAIL — undefined reference to `cr13')
C
      SUBROUTINE GAP_CR13_A
      IMPLICIT NONE
      CHARACTER, PARAMETER :: CR13 = CHAR(13)
      WRITE (*,*) 'A_NOT_CALLED'
      WRITE (*,12345,ADVANCE='NO') 'A=', CR13
12345 FORMAT (A,A)
      WRITE (*,*)
      END
