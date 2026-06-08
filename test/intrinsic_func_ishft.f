        program prog1
            implicit none
            integer c, a, b
            a = 100
            b = ishft(a, -2)
            c = ishft(a, 2)
            print *, 'the value of ishft ', a, ' and ', b, ' is ', c
        end program
