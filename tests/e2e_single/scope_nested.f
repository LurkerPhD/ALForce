      PROGRAM MAIN
      INTEGER N
      N = 0
      CALL TOP(N)
      PRINT *, 'MAIN N=', N
      END

      SUBROUTINE TOP(N)
      INTEGER N
      N = N + 1
      CALL MID(N)
      PRINT *, 'TOP N=', N
      END

      SUBROUTINE MID(N)
      INTEGER N
      N = N + 1
      PRINT *, 'MID N=', N
      END

      SUBROUTINE POLLUTER
      INTEGER N(7)
      N(7) = 0
      RETURN
      END
