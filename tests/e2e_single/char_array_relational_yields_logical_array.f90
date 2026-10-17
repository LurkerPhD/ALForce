! A comparison of two CHARACTER ARRAYS is an ARRAY comparison, so its result is
! the LOGICAL ARRAY of element-wise comparisons — never a scalar LOGICAL.
!
! The element-wise rule already existed (`arr<T,N> == arr<U,N>` over every
! comparable element type, CHARACTER included), and the `to_arr()` family
! covers an operand of any other array type.  What defeated both was the
! ASSUMED-LENGTH CHARACTER array dummy: it binds as `f2c::fstrs_view`, whose
! forwarding `operator!=` is a TEMPLATE, and a template beats a non-template
! in overload resolution — so the view's own member was selected even for an
! ARRAY operand, and it answered a `bool` (the view's first element compared
! as one CHARACTER).  `ANY(a /= b)` then had only `any(bool)` as a candidate.
!
! Measured before the fix: `no matching function for call to 'any(bool)'` and
! `cannot convert 'f2c::arr<f2c_l4, 1>' to 'bool' in return`.
program char_array_relational

  character(len=3) :: a(3) = (/ 'abc', 'def', 'ghi' /)
  character(len=3) :: b(3) = (/ 'abc', 'DEF', 'ghi' /)
  character(len=5) :: w(3) = (/ 'abc  ', 'def  ', 'ghi  '/)
  logical          :: m(3)

  ! An assumed-length dummy of the SAME declared length: the view operand.
  call same_length(a, b)

  ! A different LEN: the arrays still conform in shape, and CHARACTER of
  ! unequal length compares after padding (F2018 10.1.5.2.1).
  call shorter(w)

  ! The array result must be usable as an ARRAY: element-wise selection.
  m = a /= b
  call check_array_result(m)

  ! One CHARACTER against a CHARACTER array is element-wise as well, so it
  ! also gives an ARRAY.
  m = a(1) /= b
  if (m(1)) stop 7
  if (.not. m(2)) stop 8
  if (.not. m(3)) stop 9

  ! One CHARACTER against one CHARACTER stays a scalar LOGICAL.
  if (.not. ('ab' // 'c' /= 'xyz')) stop 10

  print *, 'ok'
contains

  subroutine same_length(x, y)
    character(len=*), intent(in) :: x(:), y(:)
    if (.not. any(x /= y)) stop 1
    if (.not. any(x == y)) stop 2
    if (count(x == y) /= 2) stop 3
    if (all(x == y)) stop 4
  end subroutine

  subroutine shorter(x)
    character(len=*), intent(in) :: x(:)
    if (.not. all(x == (/'abc  ', 'def  ', 'ghi  '/))) stop 5
    if (.not. any(x /= 'abc')) stop 6
    if (count(x /= 'abc') /= 2) stop 11
  end subroutine

  subroutine check_array_result(m)
    logical, intent(in) :: m(3)
    if (m(1)) stop 12
    if (.not. m(2)) stop 13
    if (m(3)) stop 14
  end subroutine
end program char_array_relational
