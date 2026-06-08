      function foo
        implicit none
        CHARACTER*5 aa
        integer bb, cc, foo

        aa = "hello"
        bb= 123
        cc = 321

        print*, "foo:", aa, bb, cc

        call bar("world",bb)

        foo = 0
        return

        contains 
          subroutine bar(a,b)
                implicit none
                CHARACTER*5 a
                integer b
                print*, "bar:", a, b, cc
                return
            end
      end 

      program main
        implicit none
        integer ans, foo
        ans = foo()
        print*, "main ", ans
        end