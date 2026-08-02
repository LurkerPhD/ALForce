c     NASTRAN mock: setup subroutines (kept as native Fortran)
      subroutine init_mock()
      common /mock/ iter, value, label
      integer iter
      double precision value
      character*8 label
      iter = 0
      value = 0.0d0
      label = 'INIT'
      end
