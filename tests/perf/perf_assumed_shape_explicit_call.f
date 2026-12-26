      module m_assumed_explicit
      implicit none
      contains
      subroutine worker(n, nf, fcn, bcoef)
      integer, intent(in) :: n, nf
      real(8), intent(in) :: fcn(n, nf)
      real(8), intent(inout) :: bcoef(nf, n)
      integer :: i, j
      do i = 1, n
        bcoef(1, i) = bcoef(1, i) + fcn(i, 1) * 1.0d-6
        bcoef(nf, i) = bcoef(nf, i) + fcn(i, nf) * 1.0d-6
      end do
      j = nf / 2
      bcoef(j, 1) = bcoef(j, 1) + fcn(1, j) * 1.0d-6
      end subroutine worker

      subroutine driver_assumed(nx, ny, nz, fcn, bcoef)
      integer, intent(in) :: nx, ny, nz
      real(8), intent(in) :: fcn(:,:,:)
      real(8), intent(inout) :: bcoef(:,:,:)
      integer :: iter
      do iter = 1, 40
        call worker(nx, ny * nz, fcn, bcoef)
      end do
      end subroutine driver_assumed
      end module m_assumed_explicit

      program perf_assumed_shape_explicit_call
      use m_assumed_explicit
      implicit none
      integer, parameter :: n = 90
      real(8), allocatable :: fcn(:,:,:), bcoef(:,:,:)
      integer :: i, j, k

      allocate(fcn(n, n, n), bcoef(n, n, n))
      do k = 1, n
        do j = 1, n
          do i = 1, n
            fcn(i, j, k) = 1.0d-3 * dble(mod(i + j + k, 17))
            bcoef(i, j, k) = 0.0d0
          end do
        end do
      end do

      call driver_assumed(n, n, n, fcn, bcoef)
      print '(F14.6)', bcoef(1, 1, 1) + bcoef(n, n, n)
      deallocate(fcn, bcoef)
      end program perf_assumed_shape_explicit_call
