      program main
      implicit none 
      integer arr(5)

      arr = (/1,2,3,4,5/)

      write(*,*) arr(2:4)

      arr(2:3) = 133
      
      write(*,*) arr

      end