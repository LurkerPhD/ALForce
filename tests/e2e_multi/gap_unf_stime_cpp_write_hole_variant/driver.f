C gap_unf_stime_cpp_write_hole_variant — discriminating variant: the
C buffered-record flush is forced at a BACKSPACE sync point instead of
C at CLOSE.  The base test flushes only at CLOSE, so a close-only
C anchor fix (fseeko the FILE* back to the buffer anchor inside
C close_unit) would pass it; here the BACKSPACE-triggered flush lands
C the buffered records at the FILE*'s pulled position, leaving the
C 12-byte zero hole at offset 0, and READ_STIME returns 0 (GAP FAIL).
C With the anchor-respecting flush (flush_unf_buf lands the buffer at
C unf_buf_file_pos) the records stay contiguous at offset 0 and the
C STIME round-trips (GAP PASS) — the same criterion as the base test.
C
C Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
C         LK1/L1B/WRITE_ENF_TO_L1O.f90 + UTIL/FILE_CLOSE.f90
      PROGRAM GAPDRV
      INTEGER STIME, XTIME, IS
      STIME = 826133301
C --- write phase: converted C++ FILEOPEN opens REPLACE + writes STIME ---
      CALL FILEOPEN(10, 'gap_stime_hole_variant.dat', 'REPLACE',
     &              'WRITE_STIME', STIME, IS)
      IF (IS .NE. 0) THEN
         PRINT *, 'WRITE PHASE OPEN ERR IS=', IS
         GO TO 999
      END IF
C --- converted C++ WRITEEXTRA writes a second record on the still-open
C     unit (MYSTRAN WRITE_ENF_TO_L1O writing SPC data into L1O) ---
      CALL WRITEEXTRA(10)
C --- converted C++ BACKSTEP: BACKSPACE is a sync point that flushes the
C     buffered records BEFORE repositioning — the non-CLOSE flush path
C     a close-only anchor fix cannot see ---
      CALL BACKSTEP(10)
C --- converted C++ FILECLOSE ---
      CALL FILECLOSE(10, IS)
C --- read phase: converted C++ FILEOPEN reopens OLD + reads STIME ---
      XTIME = 0
      CALL FILEOPEN(10, 'gap_stime_hole_variant.dat', 'OLD',
     &              'READ_STIME', STIME, XTIME)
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
