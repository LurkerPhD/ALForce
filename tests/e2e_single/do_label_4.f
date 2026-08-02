      subroutine foo
      DO 360 I=-1,1
      IF(I) 340,360,360
  340 print *, 'I = ', I
  360 CONTINUE
      end subroutine foo

      program main
          call foo
      end program main