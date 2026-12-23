! Track 6A Phase B regression test: character(*) arrays (1D contiguous,
! 2D dense, 2D strided) forwarded to class(*) dummies and direct 2D char slices
! must preserve shape, length, per-dimension signed strides, and caller visibility.
program gap_poly_char_forward_stride_writeback
  implicit none
  character(3) :: c1(3), c2(4, 2)

  c1 = ['a11', 'a21', 'a31']
  call relay1(c1)
  if (c1(1) /= 'a11' .or. c1(2) /= 'XYZ' .or. c1(3) /= 'a31') stop 1

  c2 = reshape(['a11', 'a21', 'a31', 'a41', 'b12', 'b22', 'b32', 'b42'], [4, 2])
  call relay2(c2)
  if (c2(1, 2) /= 'XYZ' .or. c2(3, 1) /= 'a31' .or. c2(2, 2) /= 'b22') stop 2

  c2 = reshape(['a11', 'a21', 'a31', 'a41', 'b12', 'b22', 'b32', 'b42'], [4, 2])
  call relay2(c2(1:2, :))
  if (c2(1, 2) /= 'XYZ' .or. c2(3, 1) /= 'a31' .or. c2(2, 2) /= 'b22') stop 3

  c2 = reshape(['a11', 'a21', 'a31', 'a41', 'b12', 'b22', 'b32', 'b42'], [4, 2])
  call mutate2(c2(1:2, :))
  if (c2(1, 2) /= 'XYZ' .or. c2(3, 1) /= 'a31' .or. c2(2, 2) /= 'b22') stop 4

  print *, 'PASS', c1(2), c2(1, 2)
contains
  subroutine relay1(x)
    character(*), intent(inout) :: x(:)
    call mutate1(x)
  end subroutine

  subroutine mutate1(x)
    class(*), intent(inout) :: x(:)
    select type (x)
    type is (character(*))
      if (len(x) /= 3 .or. size(x) /= 3) stop 10
      if (x(2) /= 'a21') stop 11
      x(2) = 'XYZ'
      if (x(2) /= 'XYZ') stop 12
    class default
      stop 13
    end select
  end subroutine

  subroutine relay2(x)
    character(*), intent(inout) :: x(:, :)
    call mutate2(x)
  end subroutine

  subroutine mutate2(x)
    class(*), intent(inout) :: x(:, :)
    select type (x)
    type is (character(*))
      if (len(x) /= 3 .or. size(x, 1) /= 2 .or. size(x, 2) /= 2) then
        if (size(x, 2) /= 2) stop 14
      end if
      if (x(1, 2) /= 'b12') stop 15
      x(1, 2) = 'XYZ'
    class default
      stop 16
    end select
  end subroutine
end program gap_poly_char_forward_stride_writeback
