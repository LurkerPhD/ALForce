C gap_common_block_member_same.f -- source: benchmarks/NASTRAN-95/source/mis/semint.f
C EDD cycle: semint  failure: BUILD_FAIL (bisect 20260805)
C
C COMMON block whose FIRST member has the same name as the block:
C   COMMON /SYSTEM/ SYSTEM,OUTTAP,NOGO,...
C alforce declares the member as a local common_ref named system_,
C which shadows the block-base symbol system_ that F2C_COMMON(system)
C expands to → 'no matching function for call to
C common_binder::common_binder(f2c::common_ref<float>&)'.
C
C Expected (Fortran): prints 1 2.
      PROGRAM GAP_MAIN
      COMMON /SYSTEM/ SYSTEM, OUTTAP
      INTEGER SYSTEM, OUTTAP
      SYSTEM = 1
      OUTTAP = 2
      PRINT *, SYSTEM, OUTTAP
      END
