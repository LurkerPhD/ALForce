      
      SUBROUTINE GRIDS3(I)
        INTEGER*4 I
        print *, I
      END

      program tmp
        NT(I,J,ML)=((J-1)*(ML-J))/2 + I
      CALL GRIDS3(NT(5,5,10))
      end program tmp