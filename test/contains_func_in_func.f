      function foo
        implicit none
        CHARACTER*5 aa
        integer bb, cc, foo
        real ans

        aa = "hello"
        bb= 123
        cc = 321

        print*, "foo:", aa, bb, cc

        ans =  bar("world",bb)
        print*, "foo:", ans

        foo = 0
        return

        contains 
        real function bar(a,b)
                implicit none
                CHARACTER*5 a
                integer b
                print*, "ba1:", a, b, cc
                bar = 1
                return
            end
      end 

      program main
        implicit none
        integer ans, foo
        ans = foo()
        print*, "main ", ans
        end