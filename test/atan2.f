      FUNCTION ZON3()
        REAL DENOM

        DENOM = 1.0
        ZON3 = ATAN2(1.0,DENOM)
        
        write(*,*), ZON3
        end

      program main
         call ZON3
      end