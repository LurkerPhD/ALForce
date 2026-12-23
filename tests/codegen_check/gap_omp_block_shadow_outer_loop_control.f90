! CODEGEN_CHECK
! Control test paired with gap_omp_block_shadow_outer_loop: renaming the
! BLOCK-local variable to `k` produces the same `private(i, j)`.
! CHECK: HAS private(i, j)
program gap_omp_block_shadow_outer_loop_control
  implicit none
  integer :: a(4), i, j
  a = 0
  !$omp parallel do default(none) shared(a) private(i)
  do i = 1, 4
    block
      integer :: k
      k = i + 1
      a(i) = k
    end block
    do j = 1, 3
      a(i) = a(i) + j
    end do
  end do
  !$omp end parallel do
  print *, a
end program gap_omp_block_shadow_outer_loop_control
