c     NASTRAN mock: display subroutine (kept as native Fortran)
      subroutine display()
      common /mock/ iter, value, label
      integer iter
      double precision value
      character*8 label
      write(6, '(a,i3,a,f10.6,a,a)') 'state:', iter, value, label
      end
