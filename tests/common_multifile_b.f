c     Multi-file COMMON sharing — File B
c     This file shares COMMON with common_multifile_a.f
c     When converted to C++, it must use extern "C" struct with
c     matching layout and linker symbol.

      subroutine b_init_more()
c     Declare the same COMMON /shared_data/ - but with different
c     local variable names (this is allowed and common)
      common /shared_data/ a, b, k
      real a, b
      integer k

c     Access the values set by file A
      write(6, '(a,2f8.4,i5)') 'File B init reads: ', a, b, k
      a = -1.0
      b = -2.0
      k = -99
      end

c     Another COMMON block shared across files
      subroutine b_use_workspace()
      common /workspace/ buffer(10), size
      real buffer
      integer size

      write(6, '(a,10f5.1,i5)') 'Workspace: ', buffer, size
      end

      program main
      call b_init_more()
      call b_use_workspace()
      end
