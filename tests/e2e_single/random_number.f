        program fortran_random
            implicit none
            real :: r
            call random_number(r)
            print *, "random_number ok"
        end program fortran_random