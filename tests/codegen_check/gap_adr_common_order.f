C CODEGEN_CHECK
C CHECK: F2C_COMMON(sys), bov, mach, app
C
C gap_adr_common_order — F2C_COMMON binding member order
C Source: benchmarks/NASTRAN-95/source/mis/adr.f (COMMON /BLANK/ BOV,MACH,APP)
C Prod cycle: mis/adr  Failure: BUILD_FAIL
C
C Root cause: build_common_bindings() orders F2C_COMMON members by the CURRENT
C unit's scope INSERTION order (current_scope_keys()) — the order member names
C FIRST appear in any declaration — not by the COMMON statement's own member
C order.  Here INTEGER APP and REAL MACH precede the COMMON statement, so the
C scope order is app->mach->bov while the COMMON order is bov->mach->app.
C The runtime binder chains byte offsets sequentially, so APP binds at offset 0
C and BOV at offset 8 — this unit then reads memory other units (COMMON-order
C bindings) never wrote.
C
C The CHECK asserts the CORRECT binding (bov at offset 0).  Current alforce
C emits F2C_COMMON(sys), app, mach, bov — the test FAILs now, PASSes after fix.
      SUBROUTINE SYSR
      INTEGER APP
      REAL MACH
      COMMON /SYS/ BOV,MACH,APP
      BOV = 0
      RETURN
      END
