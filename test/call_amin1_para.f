      program call_amin1
        INTEGER ISUM
        REAL*4 COLSB
        REAL*4 ROWSB
        ISUM = 1
        COLSB = 1.0
        ROWSB = 1.0
        a = amin1(FLOAT(ISUM)/(COLSB*ROWSB),3.0)
        print *,a
      end program call_amin1