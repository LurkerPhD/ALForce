      module m_vec_accum
      implicit none
      contains
      subroutine accum_step(nat, ntr, trans, grad, amat_sd, amat_dd)
        integer, intent(in) :: nat, ntr
        real(8), intent(in) :: trans(3, ntr)
        real(8), intent(inout) :: grad(:, :)
        real(8), intent(inout) :: amat_sd(:)
        real(8), intent(inout) :: amat_dd(:, :)
        real(8) :: vij(3), dg1(3), dg2(3), vec(3), rij(3)
        real(8), allocatable :: gloc(:, :)
        integer :: i, j
        real(8) :: s1, s2, tr

        allocate(gloc(3, nat))
        gloc = 0.0d0
        rij = (/ 0.3d0, -0.5d0, 0.7d0 /)
        vij = (/ 0.2d0, 0.4d0, -0.6d0 /)
        s1 = 0.75d0
        s2 = 0.25d0
        tr = 0.5d0
        do j = 1, ntr
          vec(:) = rij + trans(:, j)
          amat_sd = amat_sd + vec * s1
          amat_dd(:, 1) = amat_dd(:, 1) - vec * vec(1) * s2
          amat_dd(:, 2) = amat_dd(:, 2) - vec * vec(2) * s2
          amat_dd(:, 3) = amat_dd(:, 3) - vec * vec(3) * s2
          do i = 1, nat
            dg1(:) = s1 * vij - s2 * vec
            dg2(:) = s2 * vij + s1 * vec
            gloc(:, i) = gloc(:, i) - (dg1 + dg2) * tr
          end do
        end do
        grad = grad + gloc
        deallocate(gloc)
      end subroutine accum_step
      end module m_vec_accum

      program perf_1d_slice_whole_vec_accum
      use m_vec_accum
      implicit none
      integer, parameter :: nat = 24, ntr = 15000
      real(8) :: trans(3, ntr), grad(3, nat)
      real(8) :: amat_sd(3), amat_dd(3, 3)
      integer :: j

      do j = 1, ntr
        trans(1, j) = 1.0d-4 * dble(mod(j, 17) - 8)
        trans(2, j) = 1.0d-4 * dble(mod(j, 13) - 6)
        trans(3, j) = 1.0d-4 * dble(mod(j, 11) - 5)
      end do
      grad = 0.0d0
      amat_sd = 0.0d0
      amat_dd = 0.0d0

      call accum_step(nat, ntr, trans, grad, amat_sd, amat_dd)
      print '(3F16.6)', grad(1, nat), amat_sd(2), amat_dd(3, 1)
      end program perf_1d_slice_whole_vec_accum
