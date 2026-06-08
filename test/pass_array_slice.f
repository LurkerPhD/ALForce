      subroutine foo(a)
        integer a(*)
        write(*,*) a(1), a(2)
        end
      
      program main
        integer a(5)
        data a /1,2,3,4,5/

        call foo(a(2:3))
      end 