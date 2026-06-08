      SUBROUTINE foo(*,*)
      print*, "foo begin"
      goto 50
      print*, "branch 0"
      RETURN
      print*, "branch 1"
   50 RETURN 1
      print*, "branch 2"
   60 RETURN 2
      END

      program main

      call foo(*1,*2)
      stop
1     print*, "label 1"
      stop
2     print*, "label 2"
      stop
      end
