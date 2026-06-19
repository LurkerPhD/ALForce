      program prog
c     POSITION= specifier for OPEN
c     'ASIS'    - leave position unchanged (default for existing files)
c     'REWIND'  - position at the beginning
c     'APPEND'  - position at the end

c     Test 1: POSITION='REWIND' on new file (write, then read from beginning)
      open(1, file='fable_tmp_pos_test',
     &  form='formatted',
     &  status='unknown',
     &  position='rewind')
      write(1, '(a)') 'first line'
      write(1, '(a)') 'second line'
c     After writing, rewind and read
      rewind(1)
      read(1, '(a)') line
      write(6, '(a)') line
      close(1)

c     Test 2: POSITION='APPEND'
      open(1, file='fable_tmp_pos_test',
     &  form='formatted',
     &  status='old',
     &  position='append')
      write(1, '(a)') 'third line'
      close(1)

c     Read all lines back
      open(1, file='fable_tmp_pos_test',
     &  form='formatted',
     &  status='old',
     &  position='rewind')
      read(1, '(a)') line
      write(6, '(a)') line
      read(1, '(a)') line
      write(6, '(a)') line
      read(1, '(a)') line
      write(6, '(a)') line
      close(1)

c     Test 3: POSITION='ASIS'
      open(1, file='fable_tmp_pos_test',
     &  form='formatted',
     &  status='old',
     &  position='asis')
c     ASIS doesn't reposition - reads from wherever it was
      read(1, '(a)', end=10) line
      write(6, '(a)') line
10    continue
      close(1)

c     Test 4: ACTION= specifier
c     ACTION='READ' - read only
      open(1, file='fable_tmp_pos_test',
     &  form='formatted',
     &  status='old',
     &  action='read')
      read(1, '(a)') line
      write(6, '(a)') line
      close(1)

c     ACTION='READWRITE'
      open(1, file='fable_tmp_rw_test',
     &  form='formatted',
     &  status='unknown',
     &  action='readwrite')
      write(1, '(a)') 'rw test'
      rewind(1)
      read(1, '(a)') line
      write(6, '(a)') line
      close(1)
      end
