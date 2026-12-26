      program perf_2d_subblock_ew_map
      implicit none
      integer, parameter :: morb = 9, nk = 32, nrep = 8000
      complex(8) :: tot(morb, morb, nk), phase
      real(8) :: a(morb, morb), b(morb, morb), g
      integer :: i, j, ik, rep, m, n

      tot = (0.0d0, 0.0d0)
      do j = 1, morb
        do i = 1, morb
          a(i, j) = 1.0d-4 * dble(i + 2*j)
          b(i, j) = 1.0d-4 * dble(3*i - j)
        end do
      end do

      m = 4
      n = 4
      g = 0.85d0
      do rep = 1, nrep
        do ik = 1, nk
          phase = cmplx(cos(0.01d0*ik), sin(0.01d0*ik), kind=8)
          tot(1:m, 1:n, ik) = tot(1:m, 1:n, ik) +
     &      cmplx(a(1:m, 1:n) * g, 0.0d0, kind=8) * phase
          tot(1:m, 1:n, ik) = tot(1:m, 1:n, ik) +
     &      cmplx(b(1:m, 1:n), 0.0d0, kind=8) * phase
        end do
      end do

      print '(2F16.4)', real(tot(2, 3, 5)), aimag(tot(4, 4, nk))
      end program perf_2d_subblock_ew_map
