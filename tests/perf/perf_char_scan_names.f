C PERF_REPRO: char-by-char string scan against a fixed table of names — the
C MYSTRAN ALLOCATED_MEMORY idiom (UTIL/ALLOCATED_MEMORY.f90).  Every
C ALLOCATE/DEALLOCATE calls this to find ARRAY_NAME in the ALLOCATED_ARRAY_NAMES
C table (up to 588 entries x 31 chars) via CHARACTER(J:J) single-char compares.
C On tiny decks ~1000 alloc/dealloc => ~1000 x O(588 x len) scans.
C
C Mechanism: gfortran compiles CHARACTER*1 == CHARACTER*1 to a single byte
C compare.  The deepf2c conversion emits f2c::str_eq(array_name(j),
C table(i)(j)) which routes single chars through as_str_buf +
C fortran_str_compare (byte-loop with bounds checks) per char compare.
C PERF_RATIO 1.1
      MODULE MNAMES
        CHARACTER*8 NAMES(588)
        INTEGER NUM, FOUND
      END MODULE
      SUBROUTINE SCANNAME(ANAME, LENN)
      USE MNAMES
      CHARACTER*(*) ANAME
      INTEGER I, J, LENN
      FOUND = 0
      DO I = 1, NUM
        DO J = 1, LENN
          IF (ANAME(J:J) .NE. NAMES(I)(J:J)) GO TO 10
        ENDDO
        FOUND = I
        GO TO 20
   10   CONTINUE
      ENDDO
   20 CONTINUE
      RETURN
      END
      PROGRAM PERF_CHAR_SCAN_NAMES
      USE MNAMES
      CHARACTER*8 ANAME
      INTEGER K, I
      DO I = 1, 588
        NAMES(I) = 'ARRAY000'
      ENDDO
      ANAME = 'ARRAY123'
      NUM = 588
      DO K = 1, 20000
        CALL SCANNAME(ANAME, 8)
      ENDDO
      PRINT *, 'found =', FOUND
      END
