C CODEGEN_CHECK
C     Same unit-scoped buffer name as gap_equiv_bridge_span
C     (``_f2c_equiv_<unit>_<root>``); the program unit is MAIN.
C CHECK[I4]: HAS alignas(16) char _f2c_equiv_gap_equiv_wider_xmin
C CHECK[I4]: HAS alignas(16) char _f2c_equiv_gap_equiv_wider_sdiag
C CHECK[I4]: HAS f2c::common_ref<f2c_r4> xmin = f2c::alias<f2c_r4>(_f2c_equiv_gap_equiv_wider_xmin)
C CHECK[I4]: HAS f2c::common_ref<f2c_r4> sdiag = f2c::alias<f2c_r4>(_f2c_equiv_gap_equiv_wider_sdiag)
C CHECK[I4]: HAS f2c::common_ref<f2c_r8> dxmin = f2c::alias<f2c_r8>(xmin)
C CHECK[I4]: HAS f2c::common_ref<f2c_r8> dsdiag = f2c::alias<f2c_r8>(sdiag)
C gap_equiv_wider_member.f — Source: benchmarks/NASTRAN-95/source/mis/detgbs.f
C alforce:   FAIL (EQUIVALENCE float scalar <-> double scalar emits
C           f2c_r8& over a f2c_r4 variable, an 8-byte write over a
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
