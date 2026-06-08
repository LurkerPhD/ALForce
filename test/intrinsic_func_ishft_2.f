        program prog1
            implicit none
            integer c, a, b
            a = -1
            b = ishft(a, -1)
            c = ishft(a, 1)
            print *, 'the value of ishft ', a, ' and ', b, ' is ', c
        end program
