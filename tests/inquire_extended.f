      program prog
c     INQUIRE with additional specifiers:
c     FORMATTED, UNFORMATTED, RECL, NEXTREC, NUMBER, NAMED
      integer ios, rec_len, next
      logical lexist, lopened, lform, lunform, lnamed
      character*20 cacc, cseq, cdir, cform

c     Create a direct access file for INQUIRE testing
      open(10, file='fable_tmp_inq2_test',
     &  access='direct',
     &  form='formatted',
     &  recl=40,
     &  status='unknown')
      write(10, '(i10)', rec=1) 100
      write(10, '(i10)', rec=2) 200
      write(10, '(i10)', rec=3) 300

c     INQUIRE by unit
      inquire(unit=10,
     &  exist=lexist,
     &  opened=lopened,
     &  access=cacc,
     &  sequential=cseq,
     &  direct=cdir,
     &  formatted=cform,
     &  recl=rec_len,
     &  nextrec=next,
     &  iostat=ios)

      write(6, '(a,l1)') 'exist: ', lexist
      write(6, '(a,l1)') 'opened: ', lopened
      write(6, '(a,a)') 'access: ', cacc
      write(6, '(a,a)') 'sequential: ', cseq
      write(6, '(a,a)') 'direct: ', cdir
      write(6, '(a,a)') 'formatted: ', cform
      write(6, '(a,i5)') 'recl: ', rec_len
      write(6, '(a,i5)') 'nextrec: ', next
      write(6, '(a,i5)') 'iostat: ', ios

c     INQUIRE by file name
      inquire(file='fable_tmp_inq2_test',
     &  exist=lexist,
     &  opened=lopened,
     &  number=next,
     &  named=lnamed)

      write(6, '(a,l1)') 'file exists: ', lexist
      write(6, '(a,i5)') 'unit number: ', next
      write(6, '(a,l1)') 'named: ', lnamed

c     Test NEXTREC after reading
      read(10, '(i10)', rec=1) n
      inquire(unit=10, nextrec=next)
      write(6, '(a,i5)') 'nextrec after reading rec=1: ', next

      close(10)
      end
