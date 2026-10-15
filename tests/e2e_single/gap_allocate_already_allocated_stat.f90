! gap_allocate_already_allocated_stat
!
! F2018 7.5.6.3 / 16.9.29: executing an ALLOCATE for an object that is
! ALREADY ALLOCATED is an ERROR CONDITION.  With STAT= present the stat
! variable is assigned a POSITIVE value and NO OTHER CHANGE OCCURS -- the
! object keeps its shape, its lower bounds and its elements.  Without STAT
! the program is in error (both reference compilers terminate: gfortran
! prints "Attempting to allocate already allocated variable", ifort exits
! 151), so every arm below carries STAT=.
!
! The runtime's allocation entry point (fortran_descriptor.h's resize /
! resize_like / resize_with_elem for the native-descriptor form, and
! array_v2.h's resize for the f2c::arr form) used to deallocate() and
! re-allocate UNCONDITIONALLY, so the stat variable was left at 0 and the
! object came back with the NEW shape -- the program behaved as if the
! illegal ALLOCATE had succeeded.  Measured before the fix: this program
! reports "failures = 4" where both references report "failures = 0" (the
! three already-allocated arms and the same-shape control).
!
! Three CONTROLS, so "ALLOCATE" alone cannot be the failure: the FIRST
! ALLOCATE of each object (must succeed, STAT == 0), an ALLOCATE of the
! SAME shape as the one already held (still an error -- the rule is about
! allocatedness, not about the shape changing), and an ALLOCATE AFTER
! DEALLOCATE (must succeed).  The axis is the already-allocated state.
!
!   ARM A  rank-1 array with a non-unity lower bound (0:9), re-ALLOCATE
!          stating DIFFERENT bounds (-3:5): STAT /= 0, SIZE still 10, and
!          every element still where it was -- including which element X(0)
!          names, so a lower bound that moved would be caught too.
!   ARM B  rank-2 array, re-ALLOCATE with a smaller shape: STAT /= 0, both
!          extents and every element unchanged.
!   ARM C  an ALLOCATABLE DUMMY re-ALLOCATED by the callee -- the pattern
!          real code (repeated initialisation calls) relies on: the second
!          call must report the error and leave the actual's descriptor
!          alone.
!
! The stat VALUE itself is deliberately not printed: gfortran's is 5014 and
! ifort's is 151, so a program that prints it cannot match both references.
! The standard requires only a POSITIVE value, and that is what is checked.

program gap_alloc_already_allocated_stat

  implicit none

  integer, parameter :: n = 10

  real, allocatable :: x(:)
  real, allocatable :: m(:,:)
  integer :: ierr, i, ok, nbad
  real :: total

  nbad = 0

  ! -- (1) first ALLOCATE: must succeed, SIZE 10 over the bound 0:9 --------
  ierr = -1
  allocate(x(0:n-1), stat=ierr)
  ok = 0
  if (ierr == 0 .and. size(x) == n) ok = 1
  print '(A,I0)', 'first alloc ok   =', ok
  nbad = nbad + (1 - ok)

  ! Distinct values, so that WHICH element an index names is visible: X(I)
  ! holds I, and the array's lower bound is 0.
  do i = 0, n - 1
     x(i) = real(i)
  end do

  ! -- (2) ARM A: re-ALLOCATE, already allocated --------------------------
  ! The failed ALLOCATE states DIFFERENT bounds (-3:5) on purpose.  "No other
  ! change occurs" covers the LOWER BOUND too — and a moved bound is visible
  ! through the elements themselves, with no LBOUND() call: with lbound 0,
  ! X(0) is the first element (0.0), while a bound write that ran anyway would
  ! make X(0) name the fourth element (3.0).  Bounds are read here through the
  ! element addressing rather than LBOUND(x, 1) on purpose: a bound INTRINSIC
  ! on an allocatable local is a separate gap, and this test must be red for
  ! exactly one root cause.
  ierr = 0
  allocate(x(-3:5), stat=ierr)
  total = sum(x)
  ok = 0
  if (ierr /= 0 .and. size(x) == n) ok = 1
  if (x(0) /= 0.0 .or. x(n-1) /= real(n-1)) ok = 0
  if (total /= 0.5 * real(n) * real(n-1)) ok = 0
  print '(A,I0)', 'realloc error ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (3) CONTROL: the SAME shape is still an error ----------------------
  ierr = 0
  allocate(x(0:n-1), stat=ierr)
  total = sum(x)
  ok = 0
  if (ierr /= 0 .and. size(x) == n) ok = 1
  if (x(0) /= 0.0 .or. total /= 0.5 * real(n) * real(n-1)) ok = 0
  print '(A,I0)', 'same shape ok    =', ok
  nbad = nbad + (1 - ok)

  ! -- (4) CONTROL: ALLOCATE after DEALLOCATE must succeed ----------------
  ierr = -1
  deallocate(x, stat=ierr)
  ok = 0
  if (ierr == 0) ok = 1
  print '(A,I0)', 'deallocate ok    =', ok
  nbad = nbad + (1 - ok)
  ierr = -1
  allocate(x(0:4), stat=ierr)
  ok = 0
  if (ierr == 0 .and. size(x) == 5) ok = 1
  print '(A,I0)', 'realloc freed ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (5) ARM B: rank-2, both extents must survive the failure -----------
  ierr = -1
  allocate(m(1:2,1:3), stat=ierr)
  ok = 0
  if (ierr == 0 .and. size(m,1) == 2 .and. size(m,2) == 3) ok = 1
  print '(A,I0)', 'rank2 first ok   =', ok
  nbad = nbad + (1 - ok)
  do i = 1, 2
     m(i,1) = real(i)
  end do
  ierr = 0
  allocate(m(1:1,1:1), stat=ierr)
  total = 0.0
  do i = 1, 2
     total = total + m(i,1)
  end do
  ok = 0
  if (ierr /= 0 .and. size(m,1) == 2 .and. size(m,2) == 3 .and. total == 3.0) ok = 1
  print '(A,I0)', 'rank2 realloc ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (6) ARM C: the callee allocates through the dummy ------------------
  ! X is still size 5 here, so release it first: the arm is about the
  ! SECOND call through the same dummy.
  ierr = -1
  deallocate(x, stat=ierr)
  ierr = -1
  call grow(x, 7, ierr)
  ok = 0
  if (ierr == 0 .and. size(x) == 7) ok = 1
  print '(A,I0)', 'dummy first ok   =', ok
  nbad = nbad + (1 - ok)

  x = 2.0

  ierr = 0
  call grow(x, 3, ierr)
  total = sum(x)
  ok = 0
  if (ierr /= 0 .and. size(x) == 7 .and. total == 2.0 * 7) ok = 1
  print '(A,I0)', 'dummy realloc ok =', ok
  nbad = nbad + (1 - ok)

  ierr = -1
  deallocate(x, stat=ierr)
  ierr = -1
  call grow(x, 3, ierr)
  ok = 0
  if (ierr == 0 .and. size(x) == 3) ok = 1
  print '(A,I0)', 'dummy freed ok   =', ok
  nbad = nbad + (1 - ok)

  print '(A,I0)', 'failures         =', nbad

contains

  subroutine grow(a, n, ierr)
    ! ALLOCATE through an ALLOCATABLE dummy: argument association makes the
    ! dummy the ACTUAL itself (F2018 15.5.2.4), so the already-allocated
    ! state ALLOCATE must detect is the CALLER's -- a second call with the
    ! same actual must report the error and change nothing.
    implicit none
    integer, intent(in) :: n
    real, allocatable :: a(:)
    integer, intent(out) :: ierr
    allocate(a(n), stat=ierr)
  end subroutine grow

end program gap_alloc_already_allocated_stat
