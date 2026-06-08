      subroutine lwrupr()
   10 continue
      print*,"in main"  
      return
      entry allupper()
      print*,"in entry"
      goto 10
      end

      program main

      call lwrupr()
      call allupper()

      end
