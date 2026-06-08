        program dsin_example
            implicit none
            DOUBLE PRECISION :: x, result

            x = 1.0d0 

            result = dsin(x)

            print '(F20.10)', result
        end program dsin_example
