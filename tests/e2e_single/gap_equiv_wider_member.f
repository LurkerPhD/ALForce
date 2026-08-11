C CONVERT_ONLY
C CHECK: HAS alignas(16) char _f2c_equiv_xmin
C CHECK: HAS alignas(16) char _f2c_equiv_sdiag
C CHECK: HAS f2c_real& xmin = *reinterpret_cast<f2c_real*>(_f2c_equiv_xmin)
C CHECK: HAS f2c_real& sdiag = *reinterpret_cast<f2c_real*>(_f2c_equiv_sdiag)
C CHECK: HAS f2c_double& dxmin = *reinterpret_cast<f2c_double*>(&xmin)
C CHECK: HAS f2c_double& dsdiag = *reinterpret_cast<f2c_double*>(&sdiag)
C gap_equiv_wider_member.f — Source: benchmarks/NASTRAN-95/source/mis/detgbs.f
C deepf2c:   FAIL (EQUIVALENCE float scalar <-> double scalar emits
C           f2c_double& over a f2c_real variable, an 8-byte write over a
C           4-byte variable: strict-aliasing violation + overrun into
C           adjacent storage (detgbs.f EQUIVALENCE(XMIN,DXMIN),(SDIAG,DSDIAG)).
C           Fix: the group must be backed by an alignas(16) shared buffer.)
      PROGRAM GAP_EQUIV_WIDER
      REAL XMIN, SDIAG
      DOUBLE PRECISION DXMIN, DSDIAG
      EQUIVALENCE (XMIN, DXMIN)
      EQUIVALENCE (SDIAG, DSDIAG)
      XMIN = 1.0
      DSDIAG = 2.0D0
      SDIAG = 1.0
      DXMIN = 3.0D0
      PRINT *, XMIN, SDIAG
      END
