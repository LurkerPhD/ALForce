      subroutine foo
        implicit none
        CHARACTER*5 aa
        integer bb, cc
        real ans
        INTEGER test1(2), TEST2(2)

        aa = "hello"
        bb= 123
        cc = 321
        test1(1) = 1
        test1(2) = 2
        TEST2(1) = 0
        TEST2(2) = 0

        print*, "foo:", aa, bb, cc
        print*, "foo:", TEST1(1), TEST1(2)
        print*, "foo:", TEST2(1), TEST2(2)

        ans =  bar("world",bb)
        print*, "foo:", ans

        return

        contains 
        real function bar(a,b)
c
          implicit none
          CHARACTER*5 a
          integer b
          test2(1) = test1(1)
          test2(2) = test1(2)
          print*, "ba1:", TEST1(1), TEST1(2)
          print*, "ba1:", TEST2(1), TEST2(2)
          print*, "ba1:", a, b, cc
          bar = 1
          return
        end function bar
      end subroutine foo

      program main
        implicit none
        call foo()
        end