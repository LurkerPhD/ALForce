! alforce gap: MAXLOC/MINLOC with DIM absent give the SUBSCRIPT VECTOR
!
! Source: gcc-15 gfortran.dg/maxlocval_4.f90 and minlocval_4.f90, whose
!   rank-2 checks are `any(maxloc(a) /= (/2, 3/))` on a 3x3; mined as
!   tests_mine/e2e_single/gap_dg_maxlocval_4.f90 and
!   gap_dg_minlocval_4.f90 (DIFF).
!
! F2018 16.9.123: with DIM absent the result of MAXLOC/MINLOC is "a rank-one
! integer array of size RANK(ARRAY)" holding the SUBSCRIPTS of the first
! occurrence of the extreme — not its flat 1-based position.  The two are the
! same number only for a rank-one ARRAY, so a rank-2 result read as a scalar
! gave the flat position (7 for the maximum of a 3x3 sitting at (1,3)) where
! the standard and gfortran give (/1, 3/).
!
! A MASK, being conformable with ARRAY, selects by flat index too — it does
! not change the result's shape — so all three argument forms (no MASK, an
! array MASK, a scalar MASK) are checked.  The arrays are laid out so the
! winner is never the first element and its subscripts differ from its flat
! position, which is what separates the two answers.
module index_reduction_subscripts_mod
  real :: g(3,3)          ! a module array: static extents, own storage
end module

program index_reduction_subscripts
  use index_reduction_subscripts_mod
  implicit none
  real :: a(3,3)
  real, allocatable :: al(:,:)
  integer :: i(2), nfail
  logical :: m(3,3)
  integer :: b(2,2,2)

  nfail = 0

  ! a(i,j) = j  ->  column-major, so the maximum 3.0 fills the last column
  ! while its subscripts (/1,3/) are not its flat position (7).
  a = reshape((/ 1.0, 1.0, 1.0, &
                 2.0, 2.0, 2.0, &
                 3.0, 3.0, 3.0 /), (/ 3, 3 /))
  i = maxloc(a)
  call check('maxloc(a) rank-2', i, (/ 1, 3 /))
  i = minloc(a)
  call check('minloc(a) rank-2', i, (/ 1, 1 /))

  ! One element wins alone, at (2,3) — flat position 8.
  a = reshape((/ 1.0, 1.0, 1.0, &
                 1.0, 1.0, 1.0, &
                 1.0, 9.0, 1.0 /), (/ 3, 3 /))
  i = maxloc(a)
  call check('maxloc(a) unique winner', i, (/ 2, 3 /))
  i = minloc(a)
  call check('minloc(a) rank-2 ties', i, (/ 1, 1 /))

  ! An ARRAY MASK conformable with ARRAY — a flat selector, so it changes
  ! which element wins but not the result's shape.
  m = .true.
  m(2, 3) = .false.          ! the 9 at (2,3) is masked out
  i = maxloc(a, mask=m)
  call check('maxloc(a, mask=array)', i, (/ 1, 1 /))
  m = .false.
  m(3, 2) = .true.           ! only the 1.0 at (3,2) is selectable
  i = minloc(a, mask=m)
  call check('minloc(a, mask=array)', i, (/ 3, 2 /))
  i = maxloc(a, mask=m)
  call check('maxloc(a, mask=array, one)', i, (/ 3, 2 /))

  ! A SCALAR mask selects every element: still the subscripts, not a scalar.
  i = maxloc(a, mask=.true.)
  call check('maxloc(a, mask=.true.)', i, (/ 2, 3 /))
  i = minloc(a, mask=.true.)
  call check('minloc(a, mask=.true.)', i, (/ 1, 1 /))

  ! Rank 3: the result has rank one and size 3.
  b = 1
  b(2, 1, 2) = 7
  call check3('maxloc(b) rank-3', b, (/ 2, 1, 2 /))

  ! The same three answers through the other two array representations the
  ! runtime carries: a module array (own storage, static extents) and an
  ! ALLOCATABLE / assumed-shape dummy (a descriptor).  They are separate
  ! classes with their own whole-array overloads, so each is pinned.
  a = reshape((/ 1.0, 1.0, 1.0, &
                 1.0, 1.0, 1.0, &
                 1.0, 9.0, 1.0 /), (/ 3, 3 /))
  g = a
  i = maxloc(g)
  call check('maxloc(module array)', i, (/ 2, 3 /))
  allocate(al(3, 3))
  al = a
  i = maxloc(al)
  call check('maxloc(allocatable)', i, (/ 2, 3 /))
  i = minloc(al)
  call check('minloc(allocatable)', i, (/ 1, 1 /))
  m = .true.
  m(2, 3) = .false.
  i = maxloc(al, mask=m)
  call check('maxloc(allocatable, mask=array)', i, (/ 1, 1 /))
  m = .false.
  m(3, 2) = .true.
  i = minloc(al, mask=m)
  call check('minloc(allocatable, mask=array)', i, (/ 3, 2 /))
  call check_dummy(a)
  deallocate(al)

  if (nfail /= 0) then
     write (*, '(I0," subscript vector(s) wrong")') nfail
     stop 1
  end if
  write (*, '(A)') 'PASS'

contains

  subroutine check(label, got, ideal)
    character(len=*), intent(in) :: label
    integer, intent(in) :: got(2)
    integer, intent(in) :: ideal(2)
    if (any(got /= ideal)) then
       write (*, '(A,"  FAIL  [",2I3,"] want [",2I3,"]")') label, got, ideal
       nfail = nfail + 1
    else
       write (*, '(A,"  ok    [",2I3,"]")') label, got
    end if
  end subroutine check

  subroutine check_dummy(x)
    real, intent(in) :: x(3,3)
    integer :: got(2)
    got = maxloc(x)
    call check('maxloc(dummy)', got, (/ 2, 3 /))
    got = minloc(x)
    call check('minloc(dummy)', got, (/ 1, 1 /))
  end subroutine check_dummy

  subroutine check3(label, x, ideal)
    character(len=*), intent(in) :: label
    integer, intent(in) :: x(2,2,2)
    integer, intent(in) :: ideal(3)
    integer :: got(3)
    got = maxloc(x)
    if (any(got /= ideal)) then
       write (*, '(A,"  FAIL  [",3I3,"] want [",3I3,"]")') label, got, ideal
       nfail = nfail + 1
    else
       write (*, '(A,"  ok    [",3I3,"]")') label, got
    end if
  end subroutine check3

end program index_reduction_subscripts
