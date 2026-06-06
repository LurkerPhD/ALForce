      program prog
      complex c1, c2, c3
      double complex cd1, cd2

c     Complex literal and assignment
      c1 = (1.0, 2.0)
      c2 = (3.0, 4.0)

c     Complex arithmetic
      c3 = c1 + c2
      write(6, '(2f6.1)') c3

      c3 = c1 * c2
      write(6, '(2f6.1)') c3

c     Complex intrinsics
      write(6, '(f6.2)') abs(c1)
      write(6, '(2f6.1)') conjg(c1)

c     REAL and AIMAG
      write(6, '(f6.1)') real(c1)
      write(6, '(f6.1)') aimag(c1)

c     CMPLX constructor
      c3 = cmplx(5.0, 6.0)
      write(6, '(2f6.1)') c3

c     Double precision complex
      cd1 = (1.0d0, 2.0d0)
      cd2 = (3.0d0, 4.0d0)
      write(6, '(2f8.4)') cd1 + cd2
      end
