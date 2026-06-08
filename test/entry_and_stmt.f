      Subroutine BULKGT (*,p1)
      IMPLICIT NONE
      Integer   p1

!  If we are stack processing we are all done
        if ( ABS(p1).lt.3 ) return 1
!
      return
      end

      subroutine foo1
        integer i
        entry foo2
        i = 0
100     print*,'i value:', i
        i = i + 1
        
        call BULKGT(*100,i)
        end

        program main
                implicit none

                call foo1
                call foo2
                
        end program main