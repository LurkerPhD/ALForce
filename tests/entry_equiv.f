      PROGRAM MAIN
      COMMON /BLK/ KARR(10)
      KARR(2) = 42
      CALL FOO
      CALL BAR
      END

      SUBROUTINE FOO
      COMMON /BLK/ KARR(10)
      EQUIVALENCE (KARR(2), IVAL)
      INTEGER IVAL
      IVAL = 42
      PRINT *, 'FOO: ', IVAL
      RETURN

      ENTRY BAR
      PRINT *, 'BAR: ', IVAL
      RETURN
      END
