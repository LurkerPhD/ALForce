      SUBROUTINE foo

      GO TO 1715
      END = 3
 1715 print*, "hello world!"
      RETURN
      END


      program main
        call foo
        end