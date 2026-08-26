C gap_unf_cpp_write_clobbers_fortran_variant — two interleaved native-Fortran
C write sections between converted C++ writes on the same sequential-
C unformatted unit.
C
C Sequence (mirrors MYSTRAN LINK0/LINK1 with TWO native-Fortran TODO
C routines, BD_RBE3 and BD_SPC, each writing records between converted
C C++ FILEOPEN/WRITERBE2/FILECLOSE statements):
C   1) FILEOPEN (converted C++) opens REPLACE + writes the 4-byte STIME
C      record into the C++ runtime's unformatted record buffer (anchored
C      at offset 0) and publishes logical position 12 to the Fortran
C      runtime;
C   2) WRITERBE3 (native Fortran) writes the RBE3 rigid-element records;
C   3) WRITERBE2 (converted C++) writes the RBE2 records — its write
C      preamble must land the buffered STIME at offset 0 and re-anchor a
C      fresh buffer at the Fortran position after RBE3;
C   4) WRITEBAR3 (native Fortran) writes a SECOND set of records
C      (BAR3 elements) after the RBE2 records — the second interleave
C      transition;
C   5) WRITEBAR2 (converted C++) writes the BAR2 records — the preamble
C      must AGAIN land the buffered RBE2 records and re-anchor;
C   6) FILECLOSE (converted C++) flushes the final buffer.
C
C Pure-Fortran run: all records land contiguously, the first rigid-element
C RTYPE read back is "RBE3" and the first bar-element RTYPE is "BAR3"
C (GAP PASS).
C Mixed run with a per-instance fix (re-anchor only the FIRST divergence)
C would clobber the second Fortran write section: the first RTYPE would
C be "RBE2" or the bar RTYPE "BAR2" (GAP FAIL).
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
C         LK1/L1A-BD/BD_RBE3.f90 + LK1/L1A-BD/BD_RBE2.f90 +
C         LK1/L1A-BD/BD_BAR3.f90 + LK1/L1A-BD/BD_BAR2.f90 +
C         UTIL/FILE_CLOSE.f90
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      CHARACTER*8 RTYPE, BTYPE
      CHARACTER*32 FNAME
      FNAME = 'gap_unf_cpp_write_clobbers_fortran_variant.dat'
      STIME = 826133302
C --- write phase ---
      CALL FILEOPEN(10, FNAME, 'REPLACE', 'WRITE_STIME', STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- native FORTRAN WRITERBE3 (BD_RBE3) writes the RBE3 records ---
      CALL WRITERBE3(10)
C --- converted C++ WRITERBE2 (BD_RBE2) writes the RBE2 records ---
      CALL WRITERBE2(10)
C --- native FORTRAN WRITEBAR3 (BD_BAR3) writes the BAR3 records ---
      CALL WRITEBAR3(10)
C --- converted C++ WRITEBAR2 (BD_BAR2) writes the BAR2 records ---
      CALL WRITEBAR2(10)
C --- converted C++ FILECLOSE flushes the C++ buffer ---
      CALL FILECLOSE(10, IS)
C --- read phase ---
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
      READ(11) RTYPE
      PRINT *, 'FIRST RTYPE="', RTYPE, '"'
      IF (RTYPE .EQ. 'RBE3    ') THEN
         PRINT *, 'RBE3 OK'
      ELSE
         PRINT *, 'GAP FAIL: first rigid element is "', RTYPE, '"'
      END IF
C --- native FORTRAN reads the first bar-element RTYPE record ---
      READ(11) BTYPE
      PRINT *, 'FIRST BTYPE="', BTYPE, '"'
      IF (BTYPE .EQ. 'BAR3    ') THEN
         PRINT *, 'GAP PASS: RBE3 and BAR3 both intact'
      ELSE
         PRINT *, 'GAP FAIL: first bar element is "', BTYPE, '"'
      END IF
      CLOSE(11, STATUS='KEEP')
999   CONTINUE
      END
