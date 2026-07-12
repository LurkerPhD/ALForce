C gap_wh_mpyq.f — Source: benchmarks/NASTRAN-95/source/mis/mpyq.f
C Siege cycle: mpyq  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C ASSIGN variables set before ENTRY point but used in the entry's
C shared body (via assigned-GOTO switch).  The ENTRY function only
C scans entry_body + _scan_shared for ASSIGN statements, but the
C ASSIGN statements are in the parent body before the entry.
      SUBROUTINE SUB
      ASSIGN 100 TO LBL
      GOTO LBL
100   CONTINUE
      ENTRY ENT
      GOTO LBL
110   CONTINUE
      END

      PROGRAM MAIN
      CALL SUB
      CALL ENT
      PRINT *, 'PASS'
      END
