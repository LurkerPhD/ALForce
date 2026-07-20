C gap_autock.f — Source: benchmarks/NASTRAN-95/source/mis/autock.f
C Prod cycle: autock  Failure: CRASHED (D01-01-1A)
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (CRASHED)
C
C Root cause: COMMON /ZZZZZZ/ placeholder + EQUIVALENCE chain causes
C OSCAR (declared as INTEGER OSCAR(1)) to be emitted as a standalone
C 1-element f2c::arr instead of a pointer into the COMMON buffer.
C When accessed at indices beyond 1, the C++ accesses out of bounds.
      PROGRAM GAP_AUTOCK
      INTEGER OSCAR(1), OS(100)
      COMMON /ZZZZZZ/ CORE(1)
      EQUIVALENCE (CORE(1), OS(1))
      EQUIVALENCE (OSCAR(1), OS(50))
      OS(50) = 42
      OS(51) = 99
C     Access OSCAR at index beyond 1 — should read from OS(51) via CORE
      IF (OSCAR(2) .EQ. 99) PRINT *, 'PASS'
      IF (OSCAR(2) .NE. 99) PRINT *, 'FAIL'
      END
