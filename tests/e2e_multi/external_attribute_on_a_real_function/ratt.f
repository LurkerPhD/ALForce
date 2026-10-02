      PROGRAM PRATTR
      REAL, EXTERNAL :: SFUNCY
      REAL V
      V = SFUNCY( 3.0 )
      WRITE(*,'(F12.4)') V
      END
