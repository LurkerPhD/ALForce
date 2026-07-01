      PROGRAM MAIN
      COMMON /BLOCK1/ I, J, K
      COMMON /BLOCK2/ X, Y, Z
      INTEGER I, J, K
      REAL X, Y, Z
      CALL SETVARS(10, 20, 30)
      WRITE(6, '(3I4, 3F6.1)') I, J, K, X, Y, Z
      END
