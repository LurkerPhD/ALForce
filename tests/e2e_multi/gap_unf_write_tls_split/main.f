C main.f — Source: benchmarks/NASTRAN-95/source/mis/dumod5.f (tape-writing pattern)
C EDD cycle: dumod5  Failure: DIFF (T01-23-1A — binary tape corrupted)
C Fortran:   OK (compile & run)
C alforce:   FAIL (DIFF)
C
C Root cause: runtime write.h declares `static thread_local int
C f2c_write_depth` — one copy per translation unit.  write_builder's
C ctor/dtor (and f2c::write) are inline functions whose COMDAT
C instances the linker picks from the FIRST object on the link line.
C When that object is a DIFFERENT TU than the caller's, the ctor
C does `f2c_write_depth++` on TU-A's TLS while the dtor does
C `f2c_write_depth--` on TU-B's TLS → TU-A's depth never returns to
C 0 and accumulates.  On the 2nd WRITE to the same unit the new
C write_builder constructs with depth > 1 → `_suppressed = true` →
C every operator, in the chain returns early → no bytes written
C (the suppressed dtor emits just a stray LF).  The unformatted
C tape is truncated → INPUTT5 read fails in T01-23-1A.
C
C Reproducer: CALL PREWRITE (a different TU that instantiates
C write_builder), then write TWO unformatted records to unit 15 and
C read them back.  With the TLS split the 2nd WRITE is suppressed
C and the read-back self-check fails.
      PROGRAM MAIN
      EXTERNAL PREWRITE
      INTEGER A(3), B(3)
      DATA A / 11, 12, 13 /
      DATA B / 21, 22, 23 /
      CALL PREWRITE
      OPEN(UNIT=15, FILE='t15.bin', FORM='UNFORMATTED',
     1     STATUS='UNKNOWN')
      WRITE(15) A
      WRITE(15) B
      CLOSE(15)
      OPEN(UNIT=15, FILE='t15.bin', FORM='UNFORMATTED',
     1     STATUS='OLD')
      READ(15) A
      READ(15) B
      CLOSE(15)
      PRINT *, 'A=', A
      PRINT *, 'B=', B
      IF (A(1) .EQ. 11 .AND. B(1) .EQ. 21) THEN
          PRINT *, 'GAP-OK'
      ELSE
          PRINT *, 'GAP-FAIL'
      END IF
      END
