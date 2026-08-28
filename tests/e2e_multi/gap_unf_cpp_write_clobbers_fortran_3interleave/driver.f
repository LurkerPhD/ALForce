C gap_unf_cpp_write_clobbers_fortran_3interleave — THREE interleaved
C native-Fortran write sections between converted C++ writes on the same
C sequential-unformatted unit.
C
C Sequence:
C   1) FILEOPEN  (converted C++) opens REPLACE + writes STIME into the
C      C++ buffer (anchored at offset 0), publishes logical position;
C   2) WRITERBE3 (native Fortran) writes RBE3 records;
C   3) WRITERBE2 (converted C++) writes RBE2 records — 1st re-anchor;
C   4) WRITEBAR3 (native Fortran) writes BAR3 records;
C   5) WRITEBAR2 (converted C++) writes BAR2 records — 2nd re-anchor;
C   6) WRITEQBE3 (native Fortran) writes QBE3 records — 3rd interleave;
C   7) WRITEQBE2 (converted C++) writes QBE2 records — 3rd re-anchor;
C   8) FILECLOSE (converted C++) flushes the final buffer.
C
C Record layout on the L1F unit (each [size][data][size]):
C   rec1: STIME                     (4 bytes)
C   rec2: RBE3 RTYPE                (8 bytes, "RBE3    ")
C   rec3: RBE3 header (RELID,REFGRID,REFC,IRBE3,WT_TOT)
C   rec4-6: RBE3 triplets (IRBE3=3)
C   rec7: RBE2 RTYPE                (8 bytes, "RBE2    ")
C   rec8: RBE2 data (RELID,DGID,DDOF,IGID)
C   rec9: BAR3 RTYPE                (8 bytes, "BAR3    ")
C   rec10: BAR3 header
C   rec11-12: BAR3 triplets (IBAR3=2)
C   rec13: BAR2 RTYPE               (8 bytes, "BAR2    ")
C   rec14: BAR2 data
C   rec15: QBE3 RTYPE               (8 bytes, "QBE3    ")
C   rec16: QBE3 header
C   rec17-18: QBE3 triplets (IQBE3=2)
C   rec19: QBE2 RTYPE               (8 bytes, "QBE2    ")
C   rec20: QBE2 data
C
C A fix that only re-anchors the C++ buffer a BOUNDED number of times
C (e.g. only on the FIRST divergence, or the first two) would let the
C third native-Fortran section (QBE3) be clobbered by WRITEQBE2 or the
C final FILECLOSE flush.  The QBE3 RTYPE read back (rec15) would then be
C "QBE2" (or the RBE2/BAR2 data) instead of "QBE3" (GAP FAIL).
C
C Pure-Fortran run: all records land contiguously; first rigid RTYPE is
C "RBE3", first bar RTYPE is "BAR3", first bulk RTYPE is "QBE3" (PASS).
C Mixed run with a bounded re-anchor fix: the third section is clobbered
C (FAIL).
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      CHARACTER*8 RTYPE, BTYPE, QTYPE
      CHARACTER*64 FNAME
C --- dummy buffers to walk the record chain ---
      INTEGER RELID, REFGRID, REFC, IRBE3, I
      INTEGER GRID(8), COMP(8)
      REAL*8 WTI(8), WT_TOT
      INTEGER DGID, DDOF, IGID
      FNAME = 'gap_unf_cpp_write_clobbers_fortran_3interleave.dat'
      STIME = 826133303
C --- write phase ---
      CALL FILEOPEN(10, FNAME, 'REPLACE', 'WRITE_STIME', STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- native FORTRAN WRITERBE3 writes the RBE3 records ---
      CALL WRITERBE3(10)
C --- converted C++ WRITERBE2 writes the RBE2 records ---
      CALL WRITERBE2(10)
C --- native FORTRAN WRITEBAR3 writes the BAR3 records ---
      CALL WRITEBAR3(10)
C --- converted C++ WRITEBAR2 writes the BAR2 records ---
      CALL WRITEBAR2(10)
C --- native FORTRAN WRITEQBE3 writes the QBE3 records (3rd interleave) ---
      CALL WRITEQBE3(10)
C --- converted C++ WRITEQBE2 writes the QBE2 records (3rd re-anchor) ---
      CALL WRITEQBE2(10)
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
C --- native FORTRAN reads the first rigid-element RTYPE (rec2) ---
      READ(11) RTYPE
      PRINT *, 'FIRST RTYPE="', RTYPE, '"'
      IF (RTYPE .EQ. 'RBE3    ') THEN
         PRINT *, 'RBE3 OK'
      ELSE
         PRINT *, 'GAP FAIL: first rigid element is "', RTYPE, '"'
      END IF
C --- walk RBE3 (rec3-6) to reach RBE2 ---
      READ(11) RELID, REFGRID, REFC, IRBE3, WT_TOT
      DO I = 1, IRBE3
         READ(11) GRID(I), COMP(I), WTI(I)
      END DO
      READ(11) RTYPE
      IF (RTYPE .NE. 'RBE2    ') THEN
         PRINT *, 'GAP FAIL: record after RBE3 is "', RTYPE, '"'
         GO TO 999
      END IF
      READ(11) RELID, DGID, DDOF, IGID
C --- walk BAR3 (rec9-12) to reach BAR2 ---
      READ(11) BTYPE
      IF (BTYPE .NE. 'BAR3    ') THEN
         PRINT *, 'GAP FAIL: first bar element is "', BTYPE, '"'
         GO TO 999
      END IF
      READ(11) RELID, REFGRID, REFC, IRBE3, WT_TOT
      DO I = 1, IRBE3
         READ(11) GRID(I), COMP(I), WTI(I)
      END DO
      READ(11) RTYPE
      IF (RTYPE .NE. 'BAR2    ') THEN
         PRINT *, 'GAP FAIL: record after BAR3 is "', RTYPE, '"'
         GO TO 999
      END IF
      READ(11) RELID, DGID, DDOF, IGID
C --- read the QBE3 RTYPE (rec15) — the FIRST bulk element ---
      READ(11) QTYPE
      PRINT *, 'FIRST QTYPE="', QTYPE, '"'
      IF (QTYPE .EQ. 'QBE3    ') THEN
         PRINT *, 'GAP PASS: RBE3, BAR3, QBE3 all intact'
      ELSE
         PRINT *, 'GAP FAIL: first bulk element is "', QTYPE, '"'
      END IF
      CLOSE(11, STATUS='KEEP')
999   CONTINUE
      END
