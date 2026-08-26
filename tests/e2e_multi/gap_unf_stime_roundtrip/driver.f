C gap_unf_stime_roundtrip — Fortran driver simulating the MYSTRAN
C LINK4/LINK5 sequence around FILE_OPEN / FILE_CLOSE:
C   1) LINK4 calls FILE_OPEN(...,'WRITE_STIME','UNFORMATTED',...) — the
C      converted C++ routine opens the file and writes the 4-byte STIME
C      record into the C++ runtime's unformatted record buffer, LEAVING
C      THE UNIT OPEN (FILE_OPEN never closes);
C   2) LINK4 then writes eigenvector records on the same unit through
C      Fortran WRITE (L3A) — these accumulate in the gfortran runtime
C      buffer;
C   3) LINK4 calls FILE_CLOSE — the converted C++ close_unit flushes the
C      C++ STIME record to its own fd first, then the gfortran runtime
C      flushes its 2400-byte eigenvector block to ITS OWN fd starting at
C      offset 0, overwriting the STIME record;
C   4) LINK5 calls FILE_OPEN(...,'READ_STIME',...) and checks
C      XTIME == STIME (MYSTRAN ERROR 908 when they differ).
C
C Pure-Fortran run: both runtimes are one; STIME round-trips (GAP PASS).
C Mixed run: the C++ STIME record is overwritten by the later gfortran
C flush, so READ_STIME returns the data record's first word (11) instead
C of STIME (GAP FAIL) — exactly the *ERROR 908: WRONG SYSTEM TIME STAMP
C in the 103_one_subcase.bdf benchmark run (L3A file).
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
C         UTIL/FILE_CLOSE.f90
C Prod cycle: FILE_OPEN  Failure: DIFF (103_one_subcase.bdf — ERROR 908)
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      INTEGER BUF(4)
      DATA BUF /11, 22, 33, 44/
      STIME = 826122245
C --- write phase: converted C++ FILEOPEN opens REPLACE + writes STIME ---
      CALL FILEOPEN(10, 'gap_stime.dat', 'REPLACE', 'WRITE_STIME',
     &              STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- Fortran writes a data record on the still-open unit (LINK4→L3A) ---
      WRITE(10, IOSTAT=IS, ERR=700) BUF
      PRINT *, 'FORT WRITE IS=', IS
C --- converted C++ FILECLOSE: flushes C++ STIME, then gfortran flush
C     overwrites it from offset 0 (FILE_CLOSE pattern) ---
      CALL FILECLOSE(10, IS)
C --- read phase: converted C++ FILEOPEN reopens OLD + reads STIME ---
      XTIME = 0
      CALL FILEOPEN(10, 'gap_stime.dat', 'OLD', 'READ_STIME',
     &              STIME, XTIME)
      PRINT *, 'XTIME=', XTIME
      IF (XTIME .EQ. STIME) THEN
         PRINT *, 'GAP PASS: STIME round-trip OK'
      ELSE
         PRINT *, 'GAP FAIL: STIME mismatch, XTIME=', XTIME,
     &            ' STIME=', STIME
      END IF
      GO TO 999
700   PRINT *, 'FORT WRITE ERR IS=', IS
999   CONTINUE
      CLOSE(10, STATUS='DELETE')
      END
