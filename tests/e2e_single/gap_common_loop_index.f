C gap_common_loop_index.f — 来源: benchmarks/NASTRAN-95/source/mis/rmg.f
C 生产周期: rmg  失败: DIFF (PAKUNPK I/O error 119, NON-ASCENDING ROW NUMBER)
C 根因: COMMON /ZBLPKX/ 的成员 IROW 同时被用作嵌套 DO 循环的控制变量。
C       在 Fortran 中 DO 循环变量与 COMMON 变量共享同一存储，循环体调用的
C       子程序读取该 COMMON 变量时看到当前索引值。alforce 在把嵌套 DO 的
C       循环变量降级为局部变量时未与 COMMON 成员去重，产生局部 shadow，
C       使子程序读到 stale(初始 0)值而非当前索引。
C Fortran: 通过 (输出 15)
C alforce: 失败 (输出 0)
      SUBROUTINE ACCUM(TOTAL)
      COMMON /ZBLPKX/ AO(4), IROW
      INTEGER TOTAL
      REAL AO
      TOTAL = TOTAL + IROW
      RETURN
      END
      PROGRAM TEST
      COMMON /ZBLPKX/ AO(4), IROW
      INTEGER TOTAL
      REAL AO
      TOTAL = 0
      DO 210 JCOL = 1, 1
      DO 200 IROW = 1, 5
      CALL ACCUM(TOTAL)
  200 CONTINUE
  210 CONTINUE
      PRINT *, TOTAL
      END
