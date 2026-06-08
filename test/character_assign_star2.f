      PROGRAM main
        CHARACTER *5 CONST_STR1 
        PARAMETER (CONST_STR1 = 'helLo')
        CHARACTER CONST_STR2*5
        PARAMETER (CONST_STR2 = 'worLd')

        WRITE(*,*) CONST_STR1
        WRITE(*,*) CONST_STR2

      END
