! CODEGEN_CHECK
! Regression test for Track 1 P1: a BLOCK-local declaration named `j` must not
! suppress `private(j)` for the outer sequential DO loop after the BLOCK exits.
! CHECK: HAS private(i, j)
program gap_omp_block_shadow_outer_loop
  implicit none
  integer :: a(4), i, j
  a = 0
  !$omp parallel do default(none) shared(a) private(i)
  do i = 1, 4
    block
      integer :: j
      j = i + 1
      a(i) = j
    end block
    do j = 1, 3
      a(i) = a(i) + j
    end do
  end do
  !$omp end parallel do
  print *, a
end program gap_omp_block_shadow_outer_loop
