C gap_logical_scalar_literal — 来源: benchmarks/NASTRAN-95/source/mis/cfer3d.f
C 生产周期: cfeer4 (真正根因在 cfer3d.cpp, WIP)  失败: DIFF (D07-01-1A)
C
C 根因: cfer3d.f 调用 CFE2AO 时传 LOGICAL 字面量:
C     CALL CFE2AO (.FALSE.,V1(1),...)
C deepf2c 对 LOGICAL 形参的 .TRUE./.FALSE. 字面量实参生成
C     F2C_ABI_PROC(cfe2ao)(f2c_arg(false), ...)
C f2c_arg(false) 返回 1 字节 bool 临时变量的地址,而 Fortran 侧
C cfe2ao 的形参 LOGICAL(1) 按 4 字节 f2c_logical 读取,高 3 字节
C 是未初始化栈垃圾 → .FALSE. 被误判为 .TRUE. → (A) vs (A)-TRANSPOSE
C 选择错乱 → LANCZOS 三对角化生成错误的 D-BAR/A → FEER 收敛解数量
C 从 3 变 2 → D07-01-1A 出现 2 vs 3 个解的 DIFF。
C
C 本案例用标量 LOGICAL 形参复现同一 ABI 尺寸不匹配:
C   Fortran:   CALL GAPSUB(.FALSE.) → BRANCH_FALSE (gfortran 合法编译)
C   deepf2c:   gapsub(f2c_arg(false)) → 按 4 字节读 1 字节 bool → 误判
C
C Fortran:   通过 (输出 BRANCH_FALSE / BRANCH_TRUE)
C deepf2c:   失败 (C++ 输出 BRANCH_TRUE / BRANCH_TRUE → DIFF)
      SUBROUTINE GAPSUB(F)
      LOGICAL F
      IF (F) THEN
        WRITE (*, *) 'BRANCH_TRUE'
      ELSE
        WRITE (*, *) 'BRANCH_FALSE'
      ENDIF
      END
      PROGRAM GAPLOGARG
      CALL GAPSUB(.FALSE.)
      CALL GAPSUB(.TRUE.)
      END
