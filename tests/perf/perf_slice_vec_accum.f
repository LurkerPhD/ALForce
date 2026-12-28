C Perf micro-benchmark for 3-vector slice accumulation slowdown.
C Provenance: dftbplus/src/dftbp/dftb/hybridxc.F90
C   (addCamGradientsNeighbour_gamma, L5514/L5571/L5630).
      program perf_slice_vec_accum
      implicit none
      integer, parameter :: dp = kind(1.0d0)
      integer, parameter :: nAtom = 4, mOrb = 4
      real(dp), allocatable :: grad(:,:)
      real(dp) :: Sprime(mOrb, mOrb, 3)
      real(dp) :: c1, c2
      integer :: iter, a, b, k

      allocate(grad(3, nAtom), source=0.0d0)
      do k = 1, 3
        do b = 1, mOrb
          do a = 1, mOrb
            Sprime(a, b, k) = 0.001d0 * (a + 2*b + 3*k)
          end do
        end do
      end do
      c1 = 0.25d0
      c2 = 0.75d0
      do iter = 1, 5000000
        do a = 1, mOrb
          do b = 1, mOrb
            k = mod(iter + a + b, nAtom) + 1
            grad(:, k) = grad(:, k) + c1 * c2 * Sprime(b, a, :)
          end do
        end do
      end do
      print '(F16.4)', sum(grad)
      end program perf_slice_vec_accum
