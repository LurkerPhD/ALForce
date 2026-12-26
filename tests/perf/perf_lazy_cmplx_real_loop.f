      program perf_lazy_cmplx_real_loop
      implicit none
      integer, parameter :: nb = 16, nk = 16, nat = 8
      real(8), allocatable :: grad(:,:), sbn(:,:,:)
      complex(8) :: z
      real(8) :: dpab
      integer :: b, k, iat, rep

      allocate(grad(3, nat), sbn(nb, nk, 3))
      grad = 0.0d0
      do b = 1, nb
        do k = 1, nk
          sbn(b, k, 1) = 1.0d-3 * dble(b + k)
          sbn(b, k, 2) = 1.0d-3 * dble(b - k)
          sbn(b, k, 3) = 1.0d-3 * dble(2*b + k)
        end do
      end do
      z = cmplx(0.75d0, -0.25d0, kind=8)

      do rep = 1, 2000
        do iat = 1, nat
          dpab = 1.0d-2 * dble(iat)
          do k = 1, nk
            do b = 1, nb
              grad(:, iat) = grad(:, iat) + real(2.0d0 * z *
     &          cmplx(dpab * sbn(b, k, :), 0.0d0, kind=8), kind=8)
            end do
          end do
        end do
      end do

      print '(3F14.4)', grad(1, 1), grad(2, nat), grad(3, nat)
      deallocate(grad, sbn)
      end program perf_lazy_cmplx_real_loop
