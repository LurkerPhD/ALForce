      program perf_implied_do_ctor
      implicit none
      integer, parameter :: n = 6, niter = 2000000
      real(8) :: x(n), y(n), v(n), s, acc
      complex(8) :: zx(n), zv(n), zacc
      integer :: i, iter

      do i = 1, n
        x(i) = dble(i) * 0.125d0
        y(i) = dble(n - i + 1) * 0.25d0
        zx(i) = cmplx(x(i), -y(i), kind=8)
      end do

      acc = 0.0d0
      zacc = (0.0d0, 0.0d0)
      do iter = 1, niter
        s = 1.0d0 + 1.0d-7 * dble(iter)
        v = (/ (x(i) * s + y(i), i = 1, n) /)
        zv = (/ (zx(i) * s, i = 1, n) /)
        acc = acc + v(1) + v(n)
        zacc = zacc + zv(1) + zv(n)
      end do

      print '(3F16.4)', acc, real(zacc), aimag(zacc)
      end program perf_implied_do_ctor
