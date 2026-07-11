C tools.f — Custom subroutines shadowing Fortran intrinsic names.
      SUBROUTINE WRITE(FILE, IDATA, N, EORFLG)
      INTEGER FILE, IDATA(*), N, EORFLG
      PRINT *, 'CUSTOM WRITE called'
      RETURN
      END

      SUBROUTINE READ(FILE, IDATA, N, IEORFL, M)
      INTEGER FILE, IDATA(*), N, IEORFL, M
      PRINT *, 'CUSTOM READ called'
      RETURN
      END

      SUBROUTINE OPEN(FILE, IDATA, N, EORFLG)
      INTEGER FILE, IDATA(*), N, EORFLG
      PRINT *, 'CUSTOM OPEN called'
      RETURN
      END

      SUBROUTINE CLOSE(FILE, IDATA, N, EORFLG)
      INTEGER FILE, IDATA(*), N, EORFLG
      PRINT *, 'CUSTOM CLOSE called'
      RETURN
      END

      SUBROUTINE REWIND(FILE)
      INTEGER FILE
      PRINT *, 'CUSTOM REWIND called'
      RETURN
      END

      SUBROUTINE BACKSPACE(FILE)
      INTEGER FILE
      PRINT *, 'CUSTOM BACKSPACE called'
      RETURN
      END

      SUBROUTINE ENDFILE(FILE)
      INTEGER FILE
      PRINT *, 'CUSTOM ENDFILE called'
      RETURN
      END

      SUBROUTINE PRINT(N)
      INTEGER N
      PRINT *, 'CUSTOM PRINT called'
      RETURN
      END

      SUBROUTINE FLUSH(N)
      INTEGER N
      PRINT *, 'CUSTOM FLUSH called'
      RETURN
      END

      SUBROUTINE PAUSE(N)
      INTEGER N
      PRINT *, 'CUSTOM PAUSE called'
      RETURN
      END
