c     File B: uses COMMON /scr/ with DIFFERENT names [n, val]
c     Reads values set by file A through its own names
      subroutine show_values()
      common /scr/ n, val
      integer n
      real val
      write(6, '(i3, f6.2)') n, val
      end
