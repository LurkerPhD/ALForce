c     NASTRAN mock: solver subroutines (kept as native Fortran)
      subroutine run_solver()
      common /mock/ iter, value, label
      integer iter
      double precision value
      character*8 label
      iter = iter + 1
      value = 3.14159d0
      label = 'SOLVER'
      write(6, '(a,i3,a,f10.6)') 'solver:', iter, value
      end
