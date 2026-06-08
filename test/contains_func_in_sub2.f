      subroutine foo
        integer ans, bb
        bb = 123
        ans =  bar(bb)
        print*, "foo:", ans
        contains 
        real function bar(b)
c
          implicit none
          integer b
          print*, "ba1:", b
          bar = b + 1
          return
        end function bar
      end subroutine foo

      program main
        call foo()
        end