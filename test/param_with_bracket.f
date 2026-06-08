      subroutine foo(a)
        integer a
        print*,a
        end

      program main
        integer aa
        aa = 123
        call foo(aa+1)
        call foo((aa+1))
        end