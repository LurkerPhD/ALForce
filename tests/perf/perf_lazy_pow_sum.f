      program perf_lazy_pow_sum
      implicit none
      integer, parameter :: nat = 20, ntr = 120
      real(8), allocatable :: xyz(:,:), trans(:,:)
      real(8) :: vec(3, 3), c6t(3), u2, u3, acc
      integer :: iat, kat, ktr, rep

      allocate(xyz(3, nat), trans(3, ntr))
      do iat = 1, nat
        xyz(1, iat) = 0.3d0 * dble(iat)
        xyz(2, iat) = -0.2d0 * dble(iat)
        xyz(3, iat) = 0.1d0 * dble(iat)
      end do
      do ktr = 1, ntr
        trans(1, ktr) = 0.05d0 * dble(ktr)
        trans(2, ktr) = -0.03d0 * dble(ktr)
        trans(3, ktr) = 0.02d0 * dble(ktr)
      end do
      c6t = (/ 1.2d0, 2.3d0, 3.4d0 /)
      vec(:, 1) = (/ 0.1d0, 0.2d0, 0.3d0 /)

      acc = 0.0d0
      do rep = 1, 20
        do iat = 1, nat
          do kat = 1, nat
            if (any(abs(c6t(2:3)) < 1.0d-15)) cycle
            do ktr = 1, ntr
              vec(:, 2) = xyz(:, kat) + trans(:, ktr) - xyz(:, iat)
              u2 = sum(vec(:, 2)**2)
              if (u2 < 1.0d-15) cycle
              vec(:, 3) = vec(:, 2) - vec(:, 1)
              u3 = sum(vec(:, 3)**2)
              acc = acc + u2 + u3
            end do
          end do
        end do
      end do

      print '(F18.4)', acc
      deallocate(xyz, trans)
      end program perf_lazy_pow_sum
