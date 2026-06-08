      subroutine foo
        call bar
        contains 
            subroutine bar
                print*, "bar in foo"
            end
      end 

      program main
        call foo
        end