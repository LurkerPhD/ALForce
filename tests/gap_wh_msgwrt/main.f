C gap_wh_msgwrt/main.f — Source: benchmarks/NASTRAN-95/source/mis/msgwrt.f
C Calls MSGUNI with 1 arg, but ENTRY MSGUNI declares 0 params.
C deepf2c generates C++ header declaring msguni_() with 0 params,
C but generates msguni_(&l) call with 1 arg → BUILD_FAIL.
      PROGRAM GAP_WH_MSGWRT
      INTEGER L
      L = 42
      CALL MSGUNI(L)
      PRINT *, 'PASS'
      END
