c     gap: DOUBLE COMPLEX byte size must be 16 for EQUIVALENCE layout
      program prog
      complex*16 z(2)
      real*4 r(4)
      equivalence (z(2), r(1))
      z(2) = (2.5d0, -1.0d0)
      print *, r(3), r(4)
      end
