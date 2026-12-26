      program perf_fortran_array_ew
      implicit none
      integer, parameter :: n1 = 32, n2 = 32, n3 = 64, nc = 16384
      real(8), allocatable :: a(:,:,:), b(:,:,:)
      complex(8), allocatable :: z(:), u(:)
      real(8) :: s
      complex(8) :: cz
      integer :: i, j, k, iter

      allocate(a(n1, n2, n3), b(n1, n2, n3))
      allocate(z(nc), u(nc))

      do k = 1, n3
        do j = 1, n2
          do i = 1, n1
            a(i, j, k) = 1.0d-4 * dble(i + j + k)
            b(i, j, k) = 1.0d-4 * dble(i - j + 2*k)
          end do
        end do
      end do
      do i = 1, nc
        z(i) = cmplx(1.0d-4 * dble(i), -1.0d-4 * dble(i), kind=8)
        u(i) = cmplx(0.5d-4 * dble(i),  0.25d-4 * dble(i), kind=8)
      end do

      do iter = 1, 200
        s = 1.0d-3 * dble(mod(iter, 7) - 3)
        a = a + s * b
        a = a - 0.5d0 * s * b
        z = z - s * u
        z = z + 0.5d0 * s * u
      end do

      cz = z(1) + z(nc)
      print '(3F14.6)', a(1,1,1) + a(n1,n2,n3), real(cz), aimag(cz)
      deallocate(a, b, z, u)
      end program perf_fortran_array_ew
