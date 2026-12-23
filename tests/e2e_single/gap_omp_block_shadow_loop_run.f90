! Runtime test for Track 1 P1: OpenMP default(none) with BLOCK-local names
! shadowing outer sequential loop indices (both before and after the BLOCK),
! a strictly block-local loop index (must not leak to outer private), and a
! shadowed outer PARAMETER constant.
program gap_omp_block_shadow_loop_run
  implicit none
  integer, parameter :: bias = 10
  integer :: a(4), b(4), c(4), i, j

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

  b = 0
  !$omp parallel do default(none) shared(b) private(i)
  do i = 1, 4
    do j = 1, 3
      b(i) = b(i) + j
    end do
    block
      integer :: j
      j = i + 1
      b(i) = b(i) + j
    end block
  end do
  !$omp end parallel do

  c = 0
  !$omp parallel do default(none) shared(c) private(i)
  do i = 1, 4
    block
      integer :: k, bias
      bias = i
      do k = 1, 2
        c(i) = c(i) + k + bias
      end do
    end block
    c(i) = c(i) + bias
  end do
  !$omp end parallel do

  print *, a, b, c
  if (any(a /= [8, 9, 10, 11])) stop 1
  if (any(b /= [8, 9, 10, 11])) stop 2
  if (any(c /= [15, 17, 19, 21])) stop 3
end program gap_omp_block_shadow_loop_run
