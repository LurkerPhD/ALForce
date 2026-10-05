C gap_neg_zero_d_format.f — 来源: benchmarks/NASTRAN-95/source/mis/qparmd.f
C 生产周期: qparmd  失败: DIFF (T01-24-1A, retried 3x)
C
C 根因: qparmd.f 的复数运算会产生负零 (-0.0) 虚部:
C       - CONJ (label 210):  OUTC(2) = -INC1(2), 对虚部 +0.0 取反得 -0.0
C       - DIVC (label 150):  OUTC(2) = (INC1(2)*INC2(1) - INC1(1)*INC2(2))/DENOM,
C         0*(-x) - (+x)*0 = -0.0 - 0.0 = -0.0
C       gfortran 在 D 编辑描述符下保留负号, 输出 "-0.00000000D+00"
C       (golden: "DIVCX = (-0.19230768D-05,-0.00000000D+00)")。
C       alforce runtime 的 fortran_e_format (src/runtime/write.h) 用
C       `fabs(val) == 0.0` 判定零值, 对 -0.0 也走正零分支, 输出
C       " 0.00000000D+00" (14 字符 + 前导空格凑足 D15.8 宽度), 丢失负号。
C       该符号丢失还会改变字段宽度, 使 FORMAT 的 1H, 逗号后多出一个
C       空格, 与 Fortran 的 ",-0.00000000D+00" 产生可检测的 DIFF。
C
C Fortran:   通过 (输出 "-0.00000000D+00")
C alforce:   失败 (DIFF, 输出 " 0.00000000D+00")
      PROGRAM GAP_NEG_ZERO_D_FORMAT
      DOUBLE PRECISION DENOM, OUTC1, OUTC2
      DOUBLE PRECISION INC1R, INC1I, INC2R, INC2I
C     DIVC 复数除法: 虚部 (INC1(2)*INC2(1) - INC1(1)*INC2(2)) / DENOM
C     INC1(2)=0, INC2(2)=0 => 0*(-1) - 2*0 = -0.0 - 0.0 = -0.0
      INC1R = 2.0D0
      INC1I = 0.0D0
      INC2R = -1.0D0
      INC2I = 0.0D0
      DENOM = INC2R*INC2R + INC2I*INC2I
      OUTC1 = (INC1R*INC2R + INC1I*INC2I) / DENOM
      OUTC2 = (INC1I*INC2R - INC1R*INC2I) / DENOM
      WRITE (*,900) OUTC1, OUTC2
  900 FORMAT (1X,'DIVC = (',D15.8,1H,,D15.8,')  (OUTPUT)')
      END
