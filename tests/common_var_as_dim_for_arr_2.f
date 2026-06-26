      subroutine foo(a)
      real:: a(*)
      a(1) = 1
      a(2) = 2
      end subroutine foo
      
      SUBROUTINE AMGB1S (XYZB)
      DIMENSION XYZB(3,2)
      call foo(XYZB)
      print*, XYZB(1,1), XYZB(2,1)
      RETURN
      END

      program main
      real :: x(3, 2)
      x(1,1) = 5
      call AMGB1S(x)
      end program main