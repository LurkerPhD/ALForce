! `READ(...,IOSTAT=ios)` 撞 EOF 不终止, 由调用方判断(ios<0)。
      program prog
      integer n, ios
      n = -1
      ios = 999
      open(10, file='t_eof_tmp', status='unknown')
      close(10)
      open(10, file='t_eof_tmp')
      read(10, *, iostat=ios) n
      if (ios .lt. 0) then
        write(6, '(a)') 'IOSTAT_NEG'
      else
        write(6, '(a)') 'IOSTAT_OTHER'
      end if
      end
