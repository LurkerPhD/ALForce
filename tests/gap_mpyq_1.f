      SUBROUTINE MPYQ
C NEEDS_FNO_AUTOMATIC
      IMPLICIT INTEGER (A-Z)
      ALL  = 0
      IF (ALL .NE. 0) GO TO (900,920,940,960), ALL
900   print *, 'MPYQ:  900'
      goto 1000
920   print *, 'MPYQ:  920'
      goto 1000
940   print *, 'MPYQ:  940'
      goto 1000
960   print *, 'MPYQ:  960'
      goto 1000
1000  continue
      ENTRY MPY1V
      return
      END

      program gap_mpyq_1
        call mpyq
      end program gap_mpyq_1
