      program perf_2d_section_from_3d_slice
      implicit none
      integer, parameter :: n = 16, nrep = 40000
      real(8) :: dst(n, n), src(n, n, 4)
      integer :: i, j, k, rep, m

      do k = 1, 4
        do j = 1, n
          do i = 1, n
            src(i, j, k) = 1.0d-4 * dble(i + 3*j + 7*k)
          end do
        end do
      end do
      dst = 0.0d0

      m = 10
      do rep = 1, nrep
        k = mod(rep - 1, 4) + 1
        dst(1:m, 1:m) = src(1:m, 1:m, k)
        src(1, 1, k) = src(1, 1, k) + 1.0d-9 * dst(m, m)
      end do

      print '(2F16.8)', dst(1, 1), dst(m, m)
      end program perf_2d_section_from_3d_slice
