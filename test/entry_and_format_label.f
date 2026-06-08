      subroutine foo1
        entry foo2
        write(*,100) 'hello world'
 100    format(a12)
      end
      program main
        call foo1
        end