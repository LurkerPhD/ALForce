      program prog
c     NAMELIST: named group I/O
      integer a, b
      real c
      namelist /mynml/ a, b, c
c     Initialize values
      a = 10
      b = 20
      c = 3.14
c     Write NAMELIST to a file
      open(1, file='fable_tmp_namelist_test', status='unknown')
      write(1, mynml)
      rewind(1)
c     Reset values and read back
      a = 0
      b = 0
      c = 0.0
      read(1, mynml)
      close(1)
      write(6, '(2i3, f5.2)') a, b, c
      end
