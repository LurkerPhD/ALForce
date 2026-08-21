      PROGRAM MAIN
      IMPLICIT NONE
      CHARACTER*16 LINE
      INTEGER IOCHK
! Prepare a 3-line input file
      OPEN(9, FILE='inp.txt', STATUS='REPLACE')
      WRITE(9,'(A)') 'SOL MODES'
      WRITE(9,'(A)') 'CEND'
      WRITE(9,'(A)') 'ECHO = NONE'
      CLOSE(9)
! Open it on unit 8, C++ reads two lines, Fortran REWINDs and re-reads
      OPEN(8, FILE='inp.txt', STATUS='OLD', ACTION='READ')
      CALL CREAD
      REWIND(8)
      READ(8,'(A)',IOSTAT=IOCHK) LINE
      PRINT *, 'FIRST LINE = [', TRIM(LINE), ']'
      CLOSE(8)
      END
