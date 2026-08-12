C reader.f — stays native Fortran (mixed build: Fortran READ on a
C unit opened by the converted C++ opener.f)
      SUBROUTINE READER ( IFLAG )
      INTEGER IFLAG
      CHARACTER*80 LINE
      IFLAG = 0
      READ (11, 100, ERR=200, END=200) LINE
  100 FORMAT (A80)
      IF (LINE(1:5) .EQ. 'HELLO') THEN
         IFLAG = 1
      END IF
      RETURN
  200 CONTINUE
      IFLAG = -1
      END
