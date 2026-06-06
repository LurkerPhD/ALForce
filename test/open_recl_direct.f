      program prog
c     Direct access I/O with RECL= (record length)
c     RECL specifies the record length for direct-access files
      integer values(4), read_vals(4)
      integer ios

      values(1) = 111
      values(2) = 222
      values(3) = 333
      values(4) = 444

c     Open direct access file with RECL= (record length in bytes/words)
      open(1, file='fable_tmp_direct_test',
     &  access='direct',
     &  form='unformatted',
     &  recl=16,            ! 4 integers * 4 bytes
     &  status='unknown')

c     Write records with REC= (record number)
      write(1, rec=1, err=90) values(1)
      write(1, rec=2, err=90) values(2)
      write(1, rec=3, err=90) values(3)
      write(1, rec=4, err=90) values(4)
      close(1)

c     Read back with direct access
      open(1, file='fable_tmp_direct_test',
     &  access='direct',
     &  form='unformatted',
     &  recl=16,
     &  status='old')

c     Read in reverse order
      read(1, rec=4, iostat=ios) read_vals(4)
      read(1, rec=3, iostat=ios) read_vals(3)
      read(1, rec=2, iostat=ios) read_vals(2)
      read(1, rec=1, iostat=ios) read_vals(1)
      close(1)

      write(6, '(4i5)') read_vals

c     Direct access with formatted records
      open(1, file='fable_tmp_direct_fmt',
     &  access='direct',
     &  form='formatted',
     &  recl=20,
     &  status='unknown')
      write(1, '(i10, f10.2)', rec=1) 100, 3.14
      write(1, '(i10, f10.2)', rec=2) 200, 2.71
      close(1)

      integer n
      real r
      open(1, file='fable_tmp_direct_fmt',
     &  access='direct',
     &  form='formatted',
     &  recl=20,
     &  status='old')
      read(1, '(i10, f10.2)', rec=2) n, r
      close(1)
      write(6, '(i5, f6.2)') n, r
      goto 99

90    write(6, '(a)') 'direct access error'
99    continue
      end
