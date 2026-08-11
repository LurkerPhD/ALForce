C gap_equiv_mismatch_scratch.f — Source: benchmarks/NASTRAN-95/source/mis/detgbs.f
C NEEDS_FNO_AUTOMATIC
C deepf2c:   DIFF/CRASH (EQUIVALENCE float scalar <-> double scalar emits
C           f2c_double& over a f2c_real variable; the 8-byte write overruns
C           the 4-byte float and clobbers the adjacent local var, changing
C           output or crashing.
C           detgbs.f EQUIVALENCE(XMIN,DXMIN),(SDIAG,DSDIAG).)
      PROGRAM GAP_EQUIV_MISMATCH
      SAVE
      REAL XMIN, SDIAG
      DOUBLE PRECISION DXMIN, DSDIAG
      INTEGER NROW, I
      EQUIVALENCE (XMIN, DXMIN)
      EQUIVALENCE (SDIAG, DSDIAG)
      NROW = 3
      XMIN = 1.0
      DSDIAG = 2.0D0
      SDIAG = 1.0
      DXMIN = 3.0D0
      DO 100 I = 1, NROW
        PRINT *, I, XMIN, SDIAG
  100 CONTINUE
      END
