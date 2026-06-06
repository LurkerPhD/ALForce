      program prog
c     BACKSPACE: moves file position back by one record
      open(1, file='fable_tmp_backspace_test',
     &  form='formatted', status='unknown')
c     Write two records
      write(1, '(i3)') 111
      write(1, '(i3)') 222
      rewind(1)
c     Read first record
      read(1, '(i3)') num
      write(6, '(i3)') num
c     Read second record
      read(1, '(i3)') num
      write(6, '(i3)') num
c     Backspace one record (goes back before second record)
      backspace(1)
c     Read second record again
      read(1, '(i3)') num
      write(6, '(i3)') num
c     Backspace with ERR= branch
      backspace(1, err=10)
c     Backspace again to go before first record
      backspace(1)
      read(1, '(i3)') num
      write(6, '(i3)') num
      goto 20
   10 write(6, '(a)') 'BACKSPACE error'
   20 continue
      close(1)
      end
