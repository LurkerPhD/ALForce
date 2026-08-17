      PROGRAM MAIN
      CHARACTER*20 LINE
      INTEGER IOS
      OPEN(UNIT=7, FILE='out.txt', STATUS='REPLACE')
      WRITE(7,'(A)') 'PLACEHOLDER'
      REWIND(7)
      CALL WRITER
      REWIND(7)
      READ(7,'(A)',IOSTAT=IOS) LINE
      IF (IOS /= 0) LINE = '<EMPTY>'
      CLOSE(7)
      IF (LINE(1:15) == 'HELLO FROM C++') THEN
         PRINT *, 'PASS: line = ', LINE
      ELSE
         PRINT *, 'FAIL: line = ', LINE
      ENDIF
      END
