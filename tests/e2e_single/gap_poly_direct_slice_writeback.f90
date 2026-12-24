! Track 6A Phase B regression test: direct array sections passed to class(*)
! dummies must preserve result rank, extents, signed strides, and write-back
! across 2D slices, rank-reducing slices, reversed slices, and zero-sized slices.
program gap_poly_direct_slice_writeback
  implicit none
  integer :: a(4, 2), b(4, 3), i, j

  a = reshape([(i, i = 1, 8)], [4, 2])
  call mutate2(a(1:2, :))
  if (a(1, 2) /= 99 .or. a(3, 1) /= 3 .or. a(4, 1) /= 4) stop 1
  if (any(a(:, 1) /= [1, 2, 3, 4])) stop 2
  if (any(a(:, 2) /= [99, 6, 7, 8])) stop 3

  ! Rank-reducing slice passed directly to rank-1 class(*)
  call mutate1(a(2, :))
  if (a(2, 1) /= 2 .or. a(2, 2) /= 88) stop 4

  ! Reversed slice passed directly to rank-2 class(*)
  b = reshape([(i, i = 1, 12)], [4, 3])
  call mutate_rev(b(3:2:-1, 3:1:-2))
  if (b(3, 3) /= 11 .or. b(2, 1) /= 77) stop 5
  do j = 1, 3
    do i = 1, 4
      if (i == 2 .and. j == 1) cycle
      if (i == 3 .and. j == 3) cycle
      if (b(i, j) /= i + (j - 1) * 4) stop 6
    end do
  end do

  ! Zero-sized slices passed directly to rank-2 class(*) (matching both
  ! gfortran and ifort stride-product IS_CONTIGUOUS behavior)
  call check_zero(a(2:1, :), .false.)
  call check_zero(a(:, 2:1), .true.)

  print *, 'PASS', a(1, 2), a(2, 2), b(2, 1)
contains
  subroutine mutate2(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (integer)
      if (size(x, 1) /= 2 .or. size(x, 2) /= 2) stop 10
      if (x(1, 2) /= 5) stop 11
      x(1, 2) = 99
    class default
      stop 12
    end select
  end subroutine

  subroutine mutate1(x)
    class(*), intent(inout) :: x(:)
    select type (x)
    type is (integer)
      if (size(x) /= 2) stop 13
      if (x(1) /= 2 .or. x(2) /= 6) stop 14
      x(2) = 88
    class default
      stop 15
    end select
  end subroutine

  subroutine mutate_rev(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (integer)
      if (size(x, 1) /= 2 .or. size(x, 2) /= 2) stop 16
      if (x(1, 1) /= 11 .or. x(2, 1) /= 10 .or. x(1, 2) /= 3 .or. x(2, 2) /= 2) stop 17
      x(2, 2) = 77
    class default
      stop 18
    end select
  end subroutine

  subroutine check_zero(x, expect_contig)
    class(*), intent(in) :: x(:, :)
    logical, intent(in) :: expect_contig
    select type (x)
    type is (integer)
      if (expect_contig) then
        if (size(x, 1) /= 4 .or. size(x, 2) /= 0) stop 19
      else
        if (size(x, 1) /= 0 .or. size(x, 2) /= 2) stop 19
      end if
      if (is_contiguous(x) .neqv. expect_contig) stop 20
    class default
      stop 21
    end select
  end subroutine
end program gap_poly_direct_slice_writeback
