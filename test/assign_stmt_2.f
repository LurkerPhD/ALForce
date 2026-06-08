      program prog
      integer a
      a = 2
      if(a > 1) assign 10 to i
      write(*,*) 'This line 1 will be printed!'
      GO TO i
      PRINT *, 'This line will not be printed.'
10    continue
      write(*,*) 'This line 2 will be printed!'
      end
