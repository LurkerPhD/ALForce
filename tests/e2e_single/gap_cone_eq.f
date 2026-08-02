      SUBROUTINE CONE_EQ
      REAL    ECPT(35)
      COMMON /TRIMEX/ MECPT(35)
      INTEGER MATID2, MATID3
      EQUIVALENCE (ECPT(1), MECPT(1))
      EQUIVALENCE (ECPT(9), TS)
      EQUIVALENCE (ECPT(28), RA)
      EQUIVALENCE (ECPT(6), MATID2), (ECPT(8), MATID3)
      TS = 1.5
      RA = 2.5
      MECPT(6) = 42
      MECPT(8) = 99
      MATID2 = MATID3 + 1
      WRITE(*,*) 'TS=', TS, 'RA=', RA
      WRITE(*,*) 'MATID2=', MATID2, 'MATID3=', MATID3
      WRITE(*,*) 'ECPT(6)=', ECPT(6), 'ECPT(8)=', ECPT(8)
      WRITE(*,*) 'ECPT(9)=', ECPT(9), 'ECPT(28)=', ECPT(28)
      RETURN
      END
      PROGRAM MAIN
      CALL CONE_EQ
      END
