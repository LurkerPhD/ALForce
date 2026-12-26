      program perf_lazy_minmax_clamp
      implicit none
      integer, parameter :: n = 256
      real(8), allocatable :: sl(:), su(:), d(:), step(:)
      integer :: i, iter

      allocate(sl(n), su(n), d(n), step(n))
      do i = 1, n
        sl(i) = -1.0d0 - 0.01d0 * dble(i)
        su(i) =  1.0d0 + 0.01d0 * dble(i)
        d(i) = 0.0d0
        step(i) = 0.13d0 * sin(dble(i))
      end do

      do iter = 1, 80000
        d = max(sl, min(su, d + step))
        step = -0.99999d0 * step
      end do

      print '(F14.6)', sum(d)
      deallocate(sl, su, d, step)
      end program perf_lazy_minmax_clamp
