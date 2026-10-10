! Discriminating variant for gap: string_array_declarations.
!
! The target says only that CHARACTER array declarations must convert.  The
! obvious proxy fix is to give the runtime's CHARACTER-array view ONE
! element count and answer every shape question with it — the class of fix
! that makes ``SIZE(s)`` right (the count, if you set it to the product of
! the extents) while ``SIZE(s, dim)`` still answers the total for every
! dimension.  That proxy passes a rank-1 case and this one, which asks each
! dimension separately on a rank-2 dummy, fails on it.
!
! Both shapes that reach the runtime's CHARACTER-array view are exercised,
! each with a RUNTIME element length (CHARACTER(LEN=*) or LEN=dummy), which
! is what routes them through that view instead of a compile-time
! descriptor:
!
!   * a FLAT assumed-size dummy ``n(2,*)`` — no descriptor crosses the ABI,
!     so dim 1's answer can only come from the dummy's own declaration;
!   * an assumed-SHAPE dummy ``s(:,:)`` — the dim entries are the caller's,
!     and the element address must be the column-major one (s(2,3) is the
!     third column, not the sixth element of a row-major walk).
!
! gfortran reference output (verified):
!            2           5
!            6           2           3           4
!  wxyz
program rank2_char_shape
  implicit none
  character(len=5) :: n(2, 3)
  character(len=4) :: a(2, 3)

  n = 'cd'
  n(2, 2) = 'qrs'
  a = 'xy'
  a(2, 3) = 'wxyz'

  call flat_size(n)
  call desc_size(a)
contains
  ! Flat assumed-size dummy: the second extent belongs to the caller, so
  ! SIZE(n, 1) is a question only the declaration answers.
  subroutine flat_size(n)
    character(len=*) :: n(2, *)
    print *, size(n, 1), len(n)
  end subroutine

  ! Descriptor dummy: SIZE(s) is the product of the dim entries and
  ! SIZE(s, dim) is the dim-th entry — two different numbers off one shape.
  subroutine desc_size(s)
    character(len=*), dimension(:, :), intent(in) :: s
    print *, size(s), size(s, 1), size(s, 2), len(s)
    print *, s(2, 3)
  end subroutine
end program
