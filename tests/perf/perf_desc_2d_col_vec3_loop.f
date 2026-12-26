      program perf_desc_2d_col_vec3_loop
      implicit none
      integer, parameter :: nat = 40, ntr = 25, nrep = 40
      real(8), allocatable :: xyz(:,:), trans(:,:)
      real(8) :: vik(3), acc, r2
      integer :: iat, jat, kat, ktr, rep

      allocate(xyz(3, nat), trans(3, ntr))
      do iat = 1, nat
        xyz(1, iat) = 0.3d0 * dble(iat)
        xyz(2, iat) = -0.2d0 * dble(iat)
        xyz(3, iat) = 0.1d0 * dble(iat)
      end do
      do ktr = 1, ntr
        trans(1, ktr) = 1.1d0 * dble(ktr - 13)
        trans(2, ktr) = 0.9d0 * dble(ktr - 13)
        trans(3, ktr) = -0.7d0 * dble(ktr - 13)
      end do

      acc = 0.0d0
      do rep = 1, nrep
        do iat = 1, nat
          do jat = 1, iat
            do kat = 1, jat
              do ktr = 1, ntr
                vik(:) = xyz(:, kat) + trans(:, ktr) - xyz(:, iat)
                r2 = vik(1)*vik(1) + vik(2)*vik(2) + vik(3)*vik(3)
                if (r2 < 25.0d0) acc = acc + r2
              end do
            end do
          end do
        end do
      end do

      print '(F18.4)', acc
      deallocate(xyz, trans)
      end program perf_desc_2d_col_vec3_loop
