      SUBROUTINE foo
      INTEGER a

      a = 1
      entry foo1
      a = 2
      entry foo2
      a = 3
      call bar(*80, a)
      return
 80   print*, 'hello world'
      END

      subroutine bar(*,a)
        INTEGER a 
        if( a >2)then
            return 1
        else
            return
        endif
      end

      program   main 

        call foo
        call foo1
        call foo2
        end
