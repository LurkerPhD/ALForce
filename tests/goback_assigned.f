      program prog
c     Test ASSIGN + assigned GOTO with GOBACK variable name
c     In fixed-format Fortran, GO BACK (with space) is the same as GOBACK
      integer goback
      assign 10 to go back
      go to go back, (10)
   10 write(6, '(a)') 'PASS'
      end
