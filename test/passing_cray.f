      subroutine foo(cray)
        integer b
        pointer (cray,b(*))
        print*, b(1), b(2), b(3)
      end

      program main
        integer a(3)
        pointer(pt, a)
        pt = malloc(3*8)

        a(1) = 123
        a(2) = 456
        a(3) = 789
        print*, a

        call foo(pt)
        end