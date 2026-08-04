C gap_ais/driver.f — Fortran test driver (not converted)
      PROGRAM GAP_AIS
      REAL RR(4), ZZ(4), R
      RR(1) = 1.0
      RR(2) = 2.0
      RR(3) = 2.0
      RR(4) = 1.0
      ZZ(1) = 0.0
      ZZ(2) = 0.0
      ZZ(3) = 1.0
      ZZ(4) = 1.0
      R = AIS(4, 1, 1, RR, ZZ)
      WRITE(*,100) 'AIS=', R
      CALL CALLDKL(RR,ZZ)
  100 FORMAT(A, F20.10)
      END
