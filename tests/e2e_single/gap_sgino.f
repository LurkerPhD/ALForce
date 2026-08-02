C gap_wh_sgino.f — Source: benchmarks/NASTRAN-95/source/mds/sgino.f
C Prod cycle: sgino  Failure: BUILD_FAIL
C
C Root cause: _collect_stmt_names doesn't extract variable names
C from I/O statement unit fields (ENDFILE unit, WRITE(unit,...), etc.).
C When PTAPE is used as I/O unit only, it's never collected as
C an implicit variable. In ENTRY wrappers without the variable,
C this causes:
C   error: 'ptape' was not declared in this scope
C NEEDS_FNO_AUTOMATIC
C
C Variants covered:
C   - ENDFILE PTAPE              (ENDFILE unit)
C   - WRITE(PTAPE, '(A)') ...    (WRITE(unit, ...))
C
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (C++ build error — PTAPE not declared in entry)
      SUBROUTINE SGINO
      IMPLICIT INTEGER (A-Z)
      print *, 'SGINO begin'
      GO TO 100
      print *, 'error: should not reach here'
      ENTRY SOPEN
      print *, 'SOPEN begin'
      PTAPE = 10
      OPEN(PTAPE, FORM='FORMATTED', STATUS='SCRATCH')
      print *, 'SOPEN end'
      RETURN
      print *, 'SGINO end'
      ENTRY SCLOSE
      print *, 'SCLOSE begin'
      ENDFILE PTAPE
      print *, 'SCLOSE end'
      RETURN
      ENTRY SWRITETAPE
      WRITE(PTAPE, '(A)') 'hello'
  100 CONTINUE
      print *, 'end'
      RETURN
      END

      PROGRAM MAIN
      CALL SOPEN
      CALL SCLOSE
      CALL SWRITETAPE
      END
