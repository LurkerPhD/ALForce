! Track 6A P0 regression test: non-contiguous rank-2 array passed to an
! assumed-shape class(*) dummy must preserve per-dimension signed strides
! across association, IS_CONTIGUOUS, SELECT TYPE indexing/write-back,
! non-1 lower bounds, reversed second dimension, and deep copy (SOURCE=).
program gap_poly_rank2_noncontig_writeback
  implicit none
  integer :: a(4, 2), b(4, 3), i, j

  a = reshape([(i, i = 1, 8)], [4, 2])
  call relay_write(a(1:2, :))
  if (a(1, 2) /= 99) stop 1
  if (a(3, 1) /= 3) stop 2
  if (any(a(:, 1) /= [1, 2, 3, 4])) stop 3
  if (any(a(:, 2) /= [99, 6, 7, 8])) stop 4

  ! Reversed second dimension and non-1 lower bounds on parent array.
  b = reshape([(i, i = 1, 12)], [4, 3])
  call relay_rev_and_clone(b(2:3, 3:1:-2))
  if (b(2, 3) /= 10) stop 5
  if (b(3, 3) /= 11) stop 6
  if (b(2, 1) /= 222) stop 7
  if (b(3, 1) /= 3) stop 8
  ! Unselected elements must stay untouched.
  do j = 1, 3
    do i = 1, 4
      if (i == 2 .and. j == 1) cycle
      if (b(i, j) /= i + (j - 1) * 4) stop 9
    end do
  end do

  print *, 'PASS', a(1, 2), b(2, 1)
contains
  subroutine relay_write(x)
    integer, intent(inout) :: x(:, :)
    call mutate(x)
  end subroutine

  subroutine mutate(x)
    class(*), intent(inout) :: x(:, :)
    if (is_contiguous(x)) stop 10
    select type (x)
    type is (integer)
      if (is_contiguous(x)) stop 11
      if (x(1, 2) /= 5) stop 12
      x(1, 2) = 99
    class default
      stop 13
    end select
  end subroutine

  subroutine relay_rev_and_clone(x)
    integer, intent(inout) :: x(10:, -1:)
    call check_rev_and_clone(x)
  end subroutine

  subroutine check_rev_and_clone(x)
    class(*), intent(inout) :: x(:, :)
    class(*), allocatable :: cpy(:, :)
    if (is_contiguous(x)) stop 14
    allocate(cpy, source=x)
    if (.not. is_contiguous(cpy)) stop 15
    select type (x)
    type is (integer)
      if (x(1, 1) /= 10 .or. x(2, 1) /= 11 .or. x(1, 2) /= 2 .or. x(2, 2) /= 3) stop 16
      x(1, 2) = 222
    class default
      stop 17
    end select
    select type (cpy)
    type is (integer)
      if (cpy(1, 1) /= 10 .or. cpy(2, 1) /= 11 .or. cpy(1, 2) /= 2 .or. cpy(2, 2) /= 3) stop 18
    class default
      stop 19
    end select
    deallocate(cpy)
  end subroutine
end program gap_poly_rank2_noncontig_writeback
