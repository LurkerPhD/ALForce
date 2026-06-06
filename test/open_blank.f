      program prog
c     BLANK= specifier for OPEN: controls how blanks are interpreted
c     BLANK='NULL' - blanks are ignored (default)
c     BLANK='ZERO' - blanks are treated as zeros
      integer a, b
      character*10 str

c     Test BLANK='NULL' (default)
      open(1, file='fable_tmp_blank_test',
     &  form='formatted',
     &  status='unknown')
      write(1, '(i5)') 123
      write(1, '(i5)') 0
      close(1)

c     Read with BLANK='NULL': blanks treated as null
      open(1, file='fable_tmp_blank_test',
     &  form='formatted',
     &  blank='null',
     &  status='old')
      read(1, '(i5)') a
      read(1, '(i5)') b
      close(1)
      write(6, '(a,2i5)') 'NULL: ', a, b

c     Read with BLANK='ZERO': blanks treated as zeros
      open(1, file='fable_tmp_blank_test',
     &  form='formatted',
     &  blank='zero',
     &  status='old')
      read(1, '(i5)') a
      read(1, '(i5)') b
      close(1)
      write(6, '(a,2i5)') 'ZERO: ', a, b

c     Write a number with leading spaces
      open(1, file='fable_tmp_blank_test2',
     &  form='formatted',
     &  status='unknown')
c     "  42" has leading spaces
      write(1, '(a)') '   42'
      close(1)

      open(1, file='fable_tmp_blank_test2',
     &  form='formatted',
     &  blank='zero',
     &  status='old')
      read(1, '(i5)') a
      close(1)
c     With BLANK='ZERO', "  42" -> 42
      write(6, '(a,i5)') 'blank=zero read: ', a
      end
