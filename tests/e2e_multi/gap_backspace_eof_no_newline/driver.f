      PROGRAM GAPDRV
      CHARACTER*80 CARD
      INTEGER N, IOCHK
      OPEN(20, FILE="data.txt", STATUS="REPLACE", ACCESS="STREAM",
     &     FORM="UNFORMATTED")
      WRITE(20) "CONM2          2       2       0     7.0" // CHAR(10)
      WRITE(20) "LOAD           1     1.0     1.0       2" // CHAR(10)
      WRITE(20) "ENDDATA"
      CLOSE(20)
      N = 0
      CALL OPENFILE(10, "data.txt")
      DO
         READ(10, "(A)", IOSTAT=IOCHK) CARD
         IF (IOCHK < 0) EXIT
         IF (IOCHK > 0) THEN
            PRINT *, "READ ERR IOCHK=", IOCHK
            CYCLE
         ENDIF
         N = N + 1
         IF (CARD(1:4) .EQ. "LOAD") THEN
            CALL NEXTC0LIKE(10, CARD)
         ENDIF
      ENDDO
      PRINT *, "N=", N
      IF (N .EQ. 3) THEN
         PRINT *, "GAP PASS"
      ELSE
         PRINT *, "GAP FAIL: N=", N
      ENDIF
      CLOSE(10, STATUS="DELETE")
      END
