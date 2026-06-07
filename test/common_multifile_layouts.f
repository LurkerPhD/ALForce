c     COMMON with different layouts in different files
c     This simulates the worst-case scenario: different files declare
c     the same COMMON with different variable layouts.
c     The linker allocates the MAXIMUM size among all declarations.
c     The C++ side must use the maximum layout (union of all declarations).

c     File A layout: /mixed/ has 2 INTEGERs
      subroutine fa_set()
      common /mixed/ ia, ib
      integer ia, ib
      ia = 11
      ib = 22
      end

      subroutine fa_show()
      common /mixed/ ia, ib
      integer ia, ib
      write(6, '(a,2i5)') 'FA: ', ia, ib
      end

c     File B layout: /mixed/ has 1 INTEGER and 1 REAL (same total bytes)
      subroutine fb_show()
      common /mixed/ ja
      real rja
      integer ja
c     Reads the same memory, different interpretation
      write(6, '(a,i10)') 'FB int: ', ja
      end

c     File C layout: /mixed/ has 1 REAL and 1 INTEGER (order swapped)
      subroutine fc_set()
      common /mixed/ rx, kx
      real rx
      integer kx
      rx = 3.14
      kx = 99
      end

c     Simulated C++ side: maximum layout
      subroutine cpp_max_layout()
      common /mixed/ a, b
      integer a, b
c     C++ side should allocate the maximum of all declarations
      write(6, '(a,2i10)') 'CPP max: ', a, b
      end

      program test_mixed_layouts
c     File A sets {11, 22}
      call fa_set()
      call fa_show()
      call fb_show()
      call cpp_max_layout()

c     File C sets {3.14 bits, 99}
      call fc_set()
      call fa_show()
      call fb_show()
      call cpp_max_layout()
      end
