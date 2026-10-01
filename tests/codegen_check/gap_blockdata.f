C CODEGEN_CHECK
C CHECK: NOT F2C_ABI_PROC(gap_testbd)
C CHECK: HAS _f2c_blockdata_init
C CHECK: HAS gapcm_
      BLOCK DATA GAP_TESTBD
      COMMON /GAPCM/ A, B, C
      DATA A /1/, B /2/, C /3/
      END
