C gap_common_sign — COMMON 变量作 SIGN 第二参数
C 源: NASTRAN-95 mis/sihex2.f (COSPHI=SIGN(1.0,COSPHI))
C 根因: SIGN(1.0, COSPHI) 中 COSPHI 是 COMMON 变量(common_ref<float>),
C       sign 模板要求两参数同类型 float → 推导失败 BUILD_FAIL
C deepf2c: FAIL (BUILD_FAIL)
      PROGRAM GAP_COMMON_SIGN
      COMMON /BLK1/ X, Y
      REAL X, Y
      X = 2.0
      Y = -3.0
      X = SIGN(1.0, X)
      Y = SIGN(1.0, Y)
      PRINT *, X, Y
      END
