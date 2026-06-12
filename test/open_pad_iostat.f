      program prog
c     PAD= specifier: controls whether formatted records are padded with blanks
c     PAD='YES' - pad short records with blanks (default)
c     PAD='NO'  - do not pad; short read may fail

      character*10 str
      integer a
      integer ios

c     Write a short record (5 chars) to a file
      open(1, file='fable_tmp_pad_test',
     &  form='formatted',
     &  status='unknown')
      write(1, '(a)') 'hello'
      close(1)

c     Read with PAD='YES' (default): short records padded with blanks
      open(1, file='fable_tmp_pad_test',
     &  form='formatted',
     &  status='old',
     &  pad='yes')
c     Try to read 10 chars from a 5-char record - padded with blanks
      read(1, '(a10)') str
      write(6, '(a,a,a)') 'PAD=YES: [', str, ']'
      close(1)

c     Read with PAD='NO': short records not padded
      open(1, file='fable_tmp_pad_test',
     &  form='formatted',
     &  status='old',
     &  pad='no')
c     Try to read 10 chars from a 5-char record - may fail or return 5 chars
      read(1, '(a10)', end=10, err=10) str
      write(6, '(a,a,a)') 'PAD=NO: [', str, ']'
      goto 20
10    write(6, '(a)') 'PAD=NO: read failed (expected)'
20    continue
      close(1)

c     Test IOSTAT= on OPEN
c     Open a non-existent file for reading (should set IOSTAT)
      open(2, file='fable_tmp_nonexist_xyz',
     &  form='formatted',
     &  status='old',
     &  iostat=ios)
      write(6, '(a,i5)') 'OPEN iostat for missing file: ', ios
c     If opened, close it
      if (ios .eq. 0) close(2)

c     IOSTAT= on CLOSE
      open(2, file='fable_tmp_close_test',
     &  form='formatted',
     &  status='unknown',
     &  iostat=ios)
      write(6, '(a,i5)') 'OPEN iostat: ', ios
      write(2, '(a)') 'test'
      close(2, iostat=ios)
      write(6, '(a,i5)') 'CLOSE iostat: ', ios
      end
