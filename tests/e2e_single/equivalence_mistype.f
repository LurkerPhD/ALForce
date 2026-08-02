        subroutine foo1
            IMPLICIT INTEGER (A-Z)
            COMMON /BLANK /  P1
            EQUIVALENCE      (SCR,P1)
            real p1
            integer scr
            SCR = 123
            print*, P1
        end subroutine foo1
        subroutine foo2
            IMPLICIT INTEGER (A-Z)
            COMMON /BLANK /  P1
            EQUIVALENCE      (SCR,P1)
            SCR = 123
            print*, P1
        end subroutine foo2
        subroutine foo3
            IMPLICIT INTEGER (A-Z)
            EQUIVALENCE      (SCR,P1)
            real p1
            integer scr
            SCR = 123
            print*, P1
        end subroutine foo3
        program main
        call foo1
        call foo2
        end program main