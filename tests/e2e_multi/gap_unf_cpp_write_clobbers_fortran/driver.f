C gap_unf_cpp_write_clobbers_fortran — Fortran driver mirroring the
C MYSTRAN LINK0/LINK1 L1F sequence around FILE_OPEN:
C   1) LINK0 calls FILE_OPEN(...,'WRITE_STIME','UNFORMATTED',...) — the
C      converted C++ routine opens the file and writes the 4-byte STIME
C      record into the C++ runtime's unformatted record buffer (not yet
C      on disk);
C   2) LINK0's BD_RBE3 (native FORTRAN in the mixed build) writes the RBE3
C      rigid-element records (RTYPE + header + triplets) to the same unit
C      through libgfortran — these land at the Fortran runtime's logical
C      position (after the STIME record);
C   3) LINK0's BD_RBE2 (converted C++) writes the RBE2 records.  Its
C      f2c::write() pulls the Fortran runtime's logical position into the
C      C++ FILE*, but the C++ unformatted record buffer is still anchored
C      at offset 0 (where the STIME record is buffered); when the C++
C      buffer flushes it lands the STIME + RBE2 records at offset 0,
C      clobbering the Fortran-written RBE3 records;
C   4) LINK1's TSET_PROC_FOR_RIGELS (native FORTRAN) reopens L1F and reads
C      the rigid-element RTYPE records — the first RTYPE read is the
C      clobbered "RBE2" (or garbage) instead of the deck's first "RBE3",
C      so MYSTRAN emits *ERROR 1329 "RIGID ELEMENT TYPE MUST BE RBAR,
C      RBE1, OR RBE2 BUT IS ..." and aborts (vic/9/S30 node-surface
C      coupling RBE3 25.bdf — 21 diffs).
C
C Pure-Fortran run: one runtime, all records land contiguously, the first
C rigid-element RTYPE read back is "RBE3    " (GAP PASS).
C Mixed run: the C++ STIME+RBE2 buffer flush clobbers the Fortran-written
C RBE3 records, so the first RTYPE read back is "RBE2    " (GAP FAIL).
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
C         LK1/L1A-BD/BD_RBE3.f90 + LK1/L1A-BD/BD_RBE2.f90 +
C         UTIL/FILE_CLOSE.f90
C Prod cycle: FILE_OPEN  Failure: DIFF (vic/9/S30 node-surface coupling
C             RBE3 25.bdf — *ERROR 1329 in TSET_PROC_FOR_RIGELS)
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      CHARACTER*8 RTYPE
      CHARACTER*32 FNAME
      FNAME = 'gap_unf_cpp_write_clobbers_fortran.dat'
      STIME = 826133301
C --- write phase: converted C++ FILEOPEN opens REPLACE + writes STIME ---
      CALL FILEOPEN(10, FNAME, 'REPLACE', 'WRITE_STIME', STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- native FORTRAN WRITERBE3 (BD_RBE3) writes the RBE3 records ---
      CALL WRITERBE3(10)
C --- converted C++ WRITERBE2 (BD_RBE2) writes the RBE2 records ---
      CALL WRITERBE2(10)
C --- converted C++ FILECLOSE flushes the C++ buffer ---
      CALL FILECLOSE(10, IS)
C --- read phase: converted C++ FILEOPEN reopens OLD + reads STIME ---
      XTIME = 0
      CALL FILEOPEN(11, FNAME, 'OLD', 'READ_STIME', STIME, XTIME)
      PRINT *, 'XTIME=', XTIME
      IF (XTIME .EQ. STIME) THEN
         PRINT *, 'STIME OK'
      ELSE
         PRINT *, 'GAP FAIL: STIME mismatch, XTIME=', XTIME,
     &            ' STIME=', STIME
      END IF
C --- native FORTRAN reads the first rigid-element RTYPE record ---
C     (mirrors TSET_PROC_FOR_RIGELS READ(L1F) RTYPE)
      READ(11) RTYPE
      PRINT *, 'FIRST RTYPE="', RTYPE, '"'
      IF (RTYPE .EQ. 'RBE3    ') THEN
         PRINT *, 'GAP PASS: first rigid element is RBE3'
      ELSE
         PRINT *, 'GAP FAIL: first rigid element is "', RTYPE, '"'
      END IF
      CLOSE(11, STATUS='KEEP')
999   CONTINUE
      END
