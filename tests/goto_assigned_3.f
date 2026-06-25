      subroutine foo
      ASSIGN 200 TO ISLOPE
      J=2
      DO 200 I=1,3
        if (I .EQ. J) go to 200
        GO TO ISLOPE, (160,200)
160     print *, "160"
        goto 200
        print *, "error"

200   CONTINUE
      return
      end

      program main
        call foo
      end program main