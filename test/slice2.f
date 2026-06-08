      program main
      implicit none 
      CHARACTER*15 STR1
      CHARACTER*15 STR2

      STR1(1:12) = 'hello world!'
      STR1(3:8) = 'again!'

      write(*,*) STR1, STR2, 'end'
      end