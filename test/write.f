      program prog

      INTEGER NOUT
      INTEGER  OPT(1)
      CHARACTER(4) :: STR

      DATA  OPT/4H(a) /
      DATA NOUT /6/
  
      PRINT *, 'OPT = ', OPT
      WRITE(NOUT, OPT) 'Hello from Fortran 77!'
      END