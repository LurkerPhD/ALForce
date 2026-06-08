      subroutine foo
        implicit none
        CHARACTER*5 aa
        integer bb, cc

        aa = "hello"
        bb= 123
        cc = 321

        print*, "foo:", aa, bb, cc

        call bar("world",bb)
        print*, "foo:", aa, bb, cc

        contains 
            subroutine bar(a,b)
                implicit none
                CHARACTER*5 a
                integer b
                print*, "bar:", a, b, cc
                cc = 123
                print*, "bar:", a, b, cc
            end
      end 

      program main
        call foo
        end