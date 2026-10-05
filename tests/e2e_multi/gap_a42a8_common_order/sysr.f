C gap_a42a8_common_order — F2C_COMMON binding member order
C Source: benchmarks/NASTRAN-95/source/mis/a42a8.f (COMMON /SYSTEM/ DUMMY(40), NCPW)
C Prod cycle: mis/a42a8  Failure: DIFF
C
C Root cause: build_common_bindings() emits F2C_COMMON members in the
C MERGED layout order (first-seen across all units), not in the CURRENT
C UNIT's COMMON declaration order.  The binder chains offsets
C sequentially, so a reversed member list binds variables at wrong
C byte offsets → NCPW reads memory that was never written.
C
C a42a8.f declares  COMMON /SYSTEM/ DUMMY(40), NCPW  (dummy first,
C ncpw at offset 160).  When another unit (sysw.f, declared first in
C the merged layout) contributes NCPW to the block before DUMMY is
C seen, the generated binding becomes F2C_COMMON(sys), ncpw, dummy —
C binding ncpw at offset 0.  This unit then reads garbage.
C
C Fortran:   PASS (prints NCPW= 555)
C alforce:   FAIL (prints NCPW= 0 — wrong offset binding)
      SUBROUTINE SYSR
      COMMON /SYS/ DUMMY(40), NCPW
      PRINT *, 'NCPW=', NCPW
      RETURN
      END
