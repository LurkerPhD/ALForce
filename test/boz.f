      PROGRAM main
        INTEGER(KIND=2) :: i2
        INTEGER(KIND=4) :: i4
        
        i2 = Z'FFFF'   ! -1
        i4 = Z'FFFF'   ! 65535

        print*, i2, i4
      END
