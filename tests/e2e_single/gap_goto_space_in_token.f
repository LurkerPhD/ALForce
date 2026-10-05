C gap_goto_space_in_token.f — 来源: benchmarks/NASTRAN-95/source/mis/fvrst1.f (line 450)
C 生产周期: fvrs2a 失败: DIFF (T08-02-1A, 21 diffs)
C 根因: Fortran 固定格式中 token 可内嵌空格，"GOT O" 词法上等于 "GOTO"/"GO TO"。
C       gfortran 将其解析为 GO TO 340；alforce 将其转换为空的 if 块（丢弃跳转），
C       导致 IF 条件分支错误 → M2GG/BASEXG 矩阵路径错误 → 位移数值 DIFF。
C Fortran:   通过 (编译并运行, 输出 RIGHT PATH)
C alforce:   失败 (生成的 C++ 落入错误分支, 输出 WRONG PATH)
      PROGRAM GAP_GOTO_SPACE_IN_TOKEN
      INTEGER NCRD
      NCRD = 1
      IF (NCRD .NE. 0) GOT O 340
      PRINT *, 'WRONG PATH'
      STOP
 340  PRINT *, 'RIGHT PATH'
      END
