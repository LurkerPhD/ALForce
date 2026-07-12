C gap_wh_mpyq.f — Source: benchmarks/NASTRAN-95/source/mis/mpyq.f
C Siege cycle: mpyq  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C ASSIGN variables set before ENTRY point but used in the entry's
C shared body (via assigned-GOTO).  The ENTRY function only scans
C _entry_body + _scan_shared for ASSIGN statements, missing the
C ASSIGN in the parent body before the entry point.
      SUBROUTINE SUB
      ASSIGN 100 TO LBL
      ENTRY ENT
      GOTO LBL
100   CONTINUE
      END

      PROGRAM MAIN
      CALL SUB
      PRINT *, 'PASS'
      END
