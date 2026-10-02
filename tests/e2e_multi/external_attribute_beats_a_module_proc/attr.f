      PROGRAM PATTR
      LOGICAL, EXTERNAL :: SISNANY
      REAL V
      LOGICAL R
      V = 1.0
      R = SISNANY( V )
      WRITE(*,'(L2)') R
      END
