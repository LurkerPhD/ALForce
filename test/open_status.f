      program prog
c     STATUS= specifier comprehensive test
c     STATUS='OLD'   - file must exist
c     STATUS='NEW'    - file must NOT exist
c     STATUS='UNKNOWN' - system-dependent (default)
c     STATUS='SCRATCH' - temporary file, deleted on close
c     STATUS='REPLACE' - replace if exists, create if not

      integer ios

c     STATUS='SCRATCH': temporary file, deleted on close
      open(1, form='formatted', status='scratch')
      write(1, '(a)') 'scratch file content'
      rewind(1)
      read(1, '(a)') line
      write(6, '(a,a)') 'SCRATCH: ', line
      close(1)  ! file is deleted here

c     STATUS='REPLACE' on CLOSE: keep the file (default)
      open(1, file='fable_tmp_status_test',
     &  form='formatted',
     &  status='unknown')
      write(1, '(a)') 'test content'
      close(1)

c     STATUS='DELETE' on CLOSE: delete the file
      open(1, file='fable_tmp_status_test',
     &  form='formatted',
     &  status='old')
      close(1, status='delete')

c     Verify deletion
      open(1, file='fable_tmp_status_test',
     &  form='formatted',
     &  status='old',
     &  iostat=ios)
      write(6, '(a,i5)') 'Open deleted file iostat: ', ios
      if (ios .eq. 0) close(1)

c     STATUS='NEW': must be a new file, fails if exists
      open(1, file='fable_tmp_status_new',
     &  form='formatted',
     &  status='new',
     &  iostat=ios)
      write(6, '(a,i5)') 'STATUS=NEW iostat (first): ', ios
      if (ios .eq. 0) then
        write(1, '(a)') 'new file'
        close(1)
      endif

c     Try again with 'NEW' on existing file - should fail
      open(1, file='fable_tmp_status_new',
     &  form='formatted',
     &  status='new',
     &  iostat=ios)
      write(6, '(a,i5)') 'STATUS=NEW iostat (second): ', ios
      if (ios .eq. 0) close(1)

c     Clean up
      open(1, file='fable_tmp_status_new',
     &  form='formatted',
     &  status='old',
     &  iostat=ios)
      if (ios .eq. 0) close(1, status='delete')
      end
