C gap_alg01_2/common_src.f — COMMON-bearing unit to make the conversion
C set contain COMMON blocks (mirrors NASTRAN: other files declare COMMON,
C so ctx.common_blocks_ir is non-empty during the multi-file conversion).
      SUBROUTINE CM_SRC (X)
      COMMON /GAPCM02/ IVAL
      IVAL = 7
      X = 3.0 * IVAL
      RETURN
      END
