      SUBROUTINE WRIT
C Corresponds to NASTRAN mds/dswrit.f: WRITE direct unformatted records.
C BUF(8): 4-byte 32B / 8-byte 64B — both fit RECL=64 bytes.
      INTEGER BUF(8)
      DATA BUF /1,2,3,4,5,6,7,8/
      WRITE (22, REC=1, IOSTAT=IS) BUF
      IF (IS .NE. 0) PRINT *, 'WR ERR IS=', IS
      WRITE (22, REC=2, IOSTAT=IS) BUF
      IF (IS .NE. 0) PRINT *, 'WR2 ERR IS=', IS
      RETURN
      END
