        program prog1
            implicit none
            integer c, a, b
            a = 85
            b = 170
            c = iand(a, b)
            print *, 'the value of iand ', a, ' and ', b, ' is ', c
        end program
