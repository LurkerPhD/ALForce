      program main
      implicit none
      integer i
      do i = -1, 1
        call check_val(i, *10, *20)
        write(6, '(a,i2,a)') 'main: normal return (i=', i, ')'
        goto 99
10      write(6, '(a,i2,a)') 'main: alt return 1 (i=', i, ')'
        goto 99
20      write(6, '(a,i2,a)') 'main: alt return 2 (i=', i, ')'
99      continue
      end do
      end
