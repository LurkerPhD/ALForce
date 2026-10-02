      SUBROUTINE CHK( SRNAME, INFO )
      IMPLICIT NONE
      CHARACTER*(*)      SRNAME
      INTEGER            INFO
      LOGICAL            LERR, OK
      CHARACTER*32       SRNAMT
      INTEGER            INFOT, NOUT
      COMMON             / INFOC / INFOT, NOUT, OK, LERR
      COMMON             / SRNAMC / SRNAMT
      LERR = .TRUE.
      OK = .TRUE.
      IF( SRNAME.NE.SRNAMT ) THEN
         PRINT *, 'NAME MISMATCH'
         OK = .FALSE.
      ELSE
         PRINT *, 'NAME MATCHES'
      END IF
      IF( INFO.NE.INFOT ) PRINT *, 'INFO MISMATCH'
      END

      PROGRAM TXERBLA
      IMPLICIT NONE
      CHARACTER*32       SRNAMT
      INTEGER            INFOT, NOUT
      LOGICAL            OK, LERR
      COMMON             / INFOC / INFOT, NOUT, OK, LERR
      COMMON             / SRNAMC / SRNAMT
      INFOT = 7
      SRNAMT = 'DGEMM'
      CALL CHK( 'DGEMM', 7 )
      CALL CHK( 'DTRSV', 7 )
      CALL CHK( 'DGEMM', 9 )
      END
