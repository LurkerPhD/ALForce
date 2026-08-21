C file_io.f — Fortran-only stubs (不转换):
C   FILE_OPEN_IT: 模拟 FILE_OPEN('REPLACE','WRITE_STIME'): OPEN unit 22
C                 SEQUENTIAL UNFORMATTED + WRITE STIME record (999)
C   READ_BACK:    读回 record1 (STIME) 和 record2 (EIG_SID=111) 校验输出
      SUBROUTINE FILE_OPEN_IT ( U )
      INTEGER U
      OPEN ( U, FILE='t.l1m', FORM='UNFORMATTED',
     &       STATUS='REPLACE', POSITION='REWIND' )
      WRITE ( U ) 999
      RETURN
      END

      SUBROUTINE READ_BACK
      INTEGER I, IOS
      OPEN ( 22, FILE='t.l1m', FORM='UNFORMATTED', STATUS='OLD' )
      READ ( 22, IOSTAT=IOS ) I
      IF ( IOS .NE. 0 ) THEN
         PRINT *, 'FAIL: STIME read IOSTAT=', IOS
         RETURN
      END IF
      PRINT *, 'STIME=', I
      READ ( 22, IOSTAT=IOS ) I
      IF ( IOS .NE. 0 ) THEN
         PRINT *, 'FAIL: EIG_SID read IOSTAT=', IOS
         RETURN
      END IF
      IF ( I .EQ. 111 ) THEN
         PRINT *, 'PASS: EIG_SID=', I
      ELSE
         PRINT *, 'FAIL: EIG_SID=', I
      END IF
      CLOSE ( 22 )
      RETURN
      END
