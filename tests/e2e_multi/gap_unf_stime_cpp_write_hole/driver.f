C gap_unf_stime_cpp_write_hole — Fortran driver mirroring the MYSTRAN
C LINK0 sequence around FILE_OPEN on unit L1O:
C   1) LINK0 calls FILE_OPEN(...,'WRITE_STIME','UNFORMATTED',...) — the
C      converted C++ routine opens the file and writes the 4-byte STIME
C      record into the C++ runtime's unformatted record buffer (not yet
C      on disk), and publishes logical position 12 (end of the buffered
C      record) to the Fortran runtime via FSEEK;
C   2) LINK0 calls WRITE_ENF_TO_L1O — a CONVERTED C++ routine — which
C      writes SPC data records on the same still-open unit.  Its
C      f2c::write() pulls the Fortran runtime's logical position (12)
C      back into the C++ FILE* (fseeko to 12) and accumulates another
C      buffered record;
C   3) LINK0 calls FILE_CLOSE — the converted C++ close_unit flushes the
C      accumulated 46-byte buffer at the pulled offset 12, leaving a
C      12-byte zero hole at offset 0 (the STIME record lands at 12);
C   4) LINK0 calls FILE_OPEN(...,'READ_STIME',...) — reopening OLD and
C      reading the first record returns the zero hole, so XTIME == 0
C      instead of STIME (MYSTRAN ERROR 908).
C
C Pure-Fortran run: one runtime, records land contiguously at offset 0,
C CLOSE lands them on disk, and STIME round-trips (GAP PASS).
C Mixed run: the STIME record ends up at offset 12 (after the hole), so
C READ_STIME returns 0 (GAP FAIL) — exactly the *ERROR 908: WRONG
C SYSTEM TIME STAMP in the 103_one_subcase.bdf benchmark run (L1O file,
C where the SPC data is written by converted WRITE_ENF_TO_L1O).
C
C Distinct from gap_unf_stime_roundtrip: there the record clobbering
C STIME is a native-Fortran WRITE flushed by the gfortran runtime on its
C own fd at offset 0; here BOTH writes are converted C++ and the hole is
C caused by the position publish (FSEEK to 12) / pull (fseeko to 12)
C round trip on the buffered records.
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
C         LK1/L1B/WRITE_ENF_TO_L1O.f90 + UTIL/FILE_CLOSE.f90
C Prod cycle: FILE_OPEN  Failure: DIFF (103_one_subcase.bdf — ERROR 908)
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      STIME = 826133301
C --- write phase: converted C++ FILEOPEN opens REPLACE + writes STIME ---
      CALL FILEOPEN(10, 'gap_stime_hole.dat', 'REPLACE', 'WRITE_STIME',
     &              STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- converted C++ WRITEEXTRA writes a second record on the still-open
C     unit (MYSTRAN WRITE_ENF_TO_L1O writing SPC data into L1O) ---
      CALL WRITEEXTRA(10)
C --- converted C++ FILECLOSE: flushes the buffered records at the
C     pulled offset 12, leaving the zero hole at offset 0 ---
      CALL FILECLOSE(10, IS)
C --- read phase: converted C++ FILEOPEN reopens OLD + reads STIME ---
      XTIME = 0
      CALL FILEOPEN(10, 'gap_stime_hole.dat', 'OLD', 'READ_STIME',
     &              STIME, XTIME)
      PRINT *, 'XTIME=', XTIME
      IF (XTIME .EQ. STIME) THEN
         PRINT *, 'GAP PASS: STIME round-trip OK'
      ELSE
         PRINT *, 'GAP FAIL: STIME mismatch, XTIME=', XTIME,
     &            ' STIME=', STIME
      END IF
999   CONTINUE
      CLOSE(10, STATUS='DELETE')
      END
