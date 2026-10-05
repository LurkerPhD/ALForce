! gap_derived_member_rank2_array — a derived-type member that is a rank-2
! fixed-size array, subscripted with two indices.
!
!   type :: t
!     real :: a(2,3)
!   end type t
!   v%a(2,3) = 1.0
!
! A fixed-size member is emitted as a genuine C multi-dimensional array
! (``f2c_r4 a[2][3]``).  The member subscript path built ONE CppArrayRef
! carrying every index, and that renders as ``v.a[(2 - 1), (3 - 1)]`` — which
! in C++ is the COMMA OPERATOR, so the lvalue is the rank-1 sub-array
! ``float[3]`` rather than an element:
!
!   error: incompatible types in assignment of 'float' to 'f2c_r4 [3]'
!
! The plain-array path flattens the indices into a single subscript via
! ``_flatten_adj`` (``a[((3-1))*((1)*(2)) + ((2-1))]``); the member path did
! not.  Rank-1 members were unaffected — one index renders the same either way.
!
! Audit round 19 finding 19-4.
!
! Fortran: PASS
! alforce: FAIL before the fix (comma operator; rank-1 sub-array lvalue)
module gap_rank2_member_mod
  implicit none
  type :: mtx
    real :: a(2,3)
  end type mtx
end module gap_rank2_member_mod

program gap_rank2_member
  use gap_rank2_member_mod
  implicit none
  type(mtx) :: v
  integer :: i, j
  real :: total
  do j = 1, 3
    do i = 1, 2
      v%a(i,j) = real(i * 10 + j)
    end do
  end do
  total = 0.0
  do j = 1, 3
    do i = 1, 2
      total = total + v%a(i,j)
    end do
  end do
  write(6,'(A,F8.1)') 'sum=', total
end program gap_rank2_member
