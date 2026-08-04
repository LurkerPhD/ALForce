C gap_adr_common_order — F2C_COMMON binding member order
C Source: benchmarks/NASTRAN-95/source/mis/adr.f (COMMON /BLANK/ BOV,MACH,APP)
C Prod cycle: mis/adr  Failure: BUILD_FAIL
C
C Root cause: build_common_bindings() orders F2C_COMMON members by the CURRENT
C unit's scope INSERTION order (current_scope_keys()) — the order member names
C FIRST appear in any declaration — not by the COMMON statement's own member
C order.  Here INTEGER APP and REAL MACH precede the COMMON statement, so the
C scope order is app->mach->bov while the COMMON order is bov->mach->app.
C The runtime binder chains byte offsets sequentially, so APP binds at
C offset 0 and BOV at offset 8 — this unit then reads memory that the writer
C unit (sysw.f, which binds in COMMON order) never wrote.
C
C Fortran:   PASS (prints BOV= 555)
C deepf2c:   FAIL (prints BOV= 0 — wrong offset binding)
      SUBROUTINE SYSR
      INTEGER APP
      REAL MACH
      COMMON /SYS/ BOV,MACH,APP
      PRINT *, 'BOV=', BOV
      RETURN
      END
