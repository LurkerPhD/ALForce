c     NASTRAN mock: main program (converted to C++)
c     Calls subroutines from mis/ and mds/ directories.
      program main
      call init_mock()
      call run_solver()
      call display()
      write(6, '(a)') 'done'
      end
