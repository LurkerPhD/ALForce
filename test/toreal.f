        program prog1
            IMPLICIT NONE
            REAL  A
            CHARACTER(LEN=4) :: STR
        
            A = 4HAAAA
            STR = TRANSFER(A, STR)
            ! print *, 'chstat ', chstat
            print *, 'test ', STR
        end program
