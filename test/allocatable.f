      subroutine foo
        implicit none
        integer, allocatable :: jtab(:)
        allocate(jtab(11))
        jtab = (/1,2,3,4,5/)
        print*, jtab
        end subroutine
  
      program main
        call foo
      end program