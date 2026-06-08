      program main
        integer case(5,5), a(3)

        a = 132
        CASE(2,3) = a(3)
        print*,case
        end