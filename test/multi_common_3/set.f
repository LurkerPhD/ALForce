c     File A: uses COMMON /scr/ with names [i, x]
c     Sets values through its own names
      subroutine set_values()
      common /scr/ i, x
      integer i
      real x
      i = 42
      x = 3.14
      write(6, '(a,i3,f6.2)') 'set:', i, x
      end
