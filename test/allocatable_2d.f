      subroutine foo
        implicit none
        integer, allocatable :: jtab(:,:)
        allocate(jtab(3,4))
        jtab(1,1) = 11
        jtab(1,2) = 12
        jtab(1,3) = 13
        jtab(1,4) = 14
        jtab(2,1) = 21
        jtab(2,2) = 22
        jtab(2,3) = 23
        jtab(2,4) = 24
        jtab(3,1) = 31
        jtab(3,2) = 32
        jtab(3,3) = 33
        jtab(3,4) = 34
        print*, jtab
        end subroutine
  
      program main
        call foo
      end program
