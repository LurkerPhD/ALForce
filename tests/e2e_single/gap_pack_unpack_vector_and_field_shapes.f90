! PACK's VECTOR and UNPACK's FIELD are the arguments whose SHAPE the standard
! states as "ARRAY with DIM removed" (F2018 16.9.144 / 16.9.196), and both
! consume the mask's selected elements in array element order:
!
!   * PACK(A, MASK, VECTOR) — the result has VECTOR's shape (rank N-1), its
!     leading COUNT(MASK) elements are A's selected ones and the rest are
!     VECTOR's own; a selection longer than VECTOR keeps only the first
!     SIZE(VECTOR) of it.  A scalar MASK is gfortran's extension and selects
!     all of A or none of it.
!   * UNPACK(VEC, MASK, FIELD) — FIELD is a scalar (the element type) or has
!     MASK's shape; either way the unselected positions come from it.
!
! CHARACTER elements are the half that shows the shapes most plainly, since a
! wrong element count reads neighbouring text rather than a plausible number.
program pack_unpack_vector_field
  implicit none
  integer :: a(2, 3), vec(3), field2(2, 3), r2(2, 3)
  logical :: m2(2, 3)
  character(len=4) :: ca(2, 3), cvec(2), cfield
  character(len=4) :: cr(2, 3), cv(6)
  integer :: i, j

  a = reshape([1, 2, 3, 4, 5, 6], [2, 3])
  vec = [-1, -2, -3]
  m2 = .false.

  ! PACK(A, MASK, VECTOR) as a whole array
  m2(1, 1) = .true.
  m2(2, 2) = .true.
  print '(5i4)', pack(a, m2, vec)

  ! more selected than VECTOR: keep VECTOR's size
  m2(2, 1) = .true.
  m2(1, 3) = .true.
  m2(2, 3) = .true.
  print '(5i4)', pack(a, m2, vec)

  ! a SCALAR mask selects all of A (or none)
  print '(6i4)', pack(a, .true.)
  print '(1i4)', size(pack(a, .false.))
  print '(5i4)', pack(a, .false., vec)

  ! UNPACK with an ARRAY FIELD of the mask's shape
  field2 = reshape([-1, -2, -3, -4, -5, -6], [2, 3])
  m2 = .false.
  m2(1, 1) = .true.
  m2(2, 3) = .true.
  r2 = unpack([10, 20], m2, field2)
  do j = 1, 3
    do i = 1, 2
      write (*, '(a,i0,a,i0,a,i0)') 'r(', i, ',', j, ')=', r2(i, j)
    end do
  end do

  ! UNPACK with a SCALAR field, over a CHARACTER element type
  ca(1, 1) = 'aa'
  ca(2, 1) = 'bb'
  ca(1, 2) = 'cc'
  ca(2, 2) = 'dd'
  ca(1, 3) = 'ee'
  ca(2, 3) = 'ff'
  cvec(1) = 'XX'
  cvec(2) = 'YY'
  cfield = '....'
  m2 = .false.
  m2(1, 1) = .true.
  m2(2, 3) = .true.
  cr = unpack(cvec, m2, cfield)
  do j = 1, 3
    do i = 1, 2
      write (*, '(a,i0,a,i0,a,a)') 'c(', i, ',', j, ')=', trim(cr(i, j))
    end do
  end do

end program pack_unpack_vector_field

