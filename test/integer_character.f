        program prog1
            IMPLICIT NONE
            integer  chstat
            parameter (chstat=4hSTAT)
            CHARACTER(LEN=4) :: STR
           
            STR = TRANSFER(chstat, STR)
            ! print *, 'chstat ', chstat
            print *, 'test ', STR
        end program
