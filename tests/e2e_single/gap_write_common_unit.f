C gap_write_common_unit.f -- source: benchmarks/NASTRAN-95/source/mis/format.f
C EDD cycle: format/itmprt  failure: BUILD_FAIL (bisect 20260805)
C
C WRITE with a COMMON-block unit and a REAL format array:
C   REAL FF(6)           ! format stored in REAL array (NASTRAN style)
C   COMMON /SYSTEM/ MOUT
C   WRITE (MO,FF,ERR=20) L1, ...
C alforce emits  f2c::write(mo, ff)  where mo is common_ref<int> and
C ff is arr<float> → 'no matching function for call to
C write(f2c::common_ref<int>&, f2c::arr<float>&)'.
C
C Expected (Fortran): prints   42
      PROGRAM GAP_MAIN
      INTEGER MOUT
      COMMON /SYSTEM/ MOUT
      REAL FF(6)
      FF(1) = 4H(I5
      FF(2) = 4H   )
      MOUT = 6
      WRITE(MOUT, FF) 42
      END
