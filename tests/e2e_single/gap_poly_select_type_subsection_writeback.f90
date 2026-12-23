! Track 6A Phase B regression test: slicing and SUM() over a non-contiguous
! SELECT TYPE associate name must honor parent signed strides and non-1 bounds.
program gap_poly_select_type_subsection_writeback
  implicit none
  integer :: a(4, 2), b(4, 3), i, j

  ! Column slice SUM + whole-column write-back via relay
  a = reshape([(i, i = 1, 8)], [4, 2])
  call relay_col(a(1:2, :))
  if (any(a(1:2, 2) /= 99) .or. a(3, 1) /= 3 .or. a(4, 1) /= 4) stop 1
  if (any(a(3:4, 2) /= [7, 8])) stop 2

  ! Rectangular subsection write-back via relay
  a = reshape([(i, i = 1, 8)], [4, 2])
  call relay_rect(a(1:2, :))
  if (any(a(1:2, 2) /= 77) .or. a(3, 1) /= 3 .or. a(4, 1) /= 4) stop 3

  ! Reversed second dimension and non-1 lower bounds
  b = reshape([(i, i = 1, 12)], [4, 3])
  call relay_rev(b(2:3, 3:1:-2))
  if (b(2, 1) /= 55 .or. b(3, 1) /= 55) stop 4
  if (b(2, 3) /= 10 .or. b(3, 3) /= 11) stop 5
  do j = 1, 3
    do i = 1, 4
      if (j == 1 .and. (i == 2 .or. i == 3)) cycle
      if (b(i, j) /= i + (j - 1) * 4) stop 6
    end do
  end do

  ! Direct contiguous SUM inside SELECT TYPE
  call check_dense_sum(reshape([1, 2, 3, 4], [2, 2]))

  print *, 'PASS', a(1, 2), b(2, 1)
contains
  subroutine relay_col(x)
    integer, intent(inout) :: x(:, :)
    call mutate_col(x)
  end subroutine

  subroutine mutate_col(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (integer)
      if (sum(x(:, 2)) /= 11) stop 10
      x(:, 2) = 99
    class default
      stop 11
    end select
  end subroutine

  subroutine relay_rect(x)
    integer, intent(inout) :: x(:, :)
    call mutate_rect(x)
  end subroutine

  subroutine mutate_rect(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (integer)
      if (x(1, 2) /= 5) stop 12
      x(1:2, 2:2) = 77
    class default
      stop 13
    end select
  end subroutine

  subroutine relay_rev(x)
    integer, intent(inout) :: x(10:, -1:)
    call mutate_rev(x)
  end subroutine

  subroutine mutate_rev(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (integer)
      if (sum(x(:, 2)) /= 5) stop 14
      x(:, 2) = 55
    class default
      stop 15
    end select
  end subroutine

  subroutine check_dense_sum(x)
    class(*), intent(in) :: x(:, :)
    select type (x)
    type is (integer)
      if (sum(x(:, 2)) /= 7) stop 16
    class default
      stop 17
    end select
  end subroutine
end program gap_poly_select_type_subsection_writeback
