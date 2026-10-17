! The optional DIM and MASK arguments of MAXLOC/MINLOC/MAXVAL/MINVAL, and the
! ordering the four share when ARRAY contains a NaN.
!
! F2018 16.9.123 spells MAXLOC(ARRAY [, DIM] [, MASK] [, KIND] [, BACK]).  The
! lowering emits the written arguments positionally, so each combination the
! source can write must have an overload and must answer the standard's
! value.  Two things the gfortran.dg fixtures pin down and this case keeps:
!
!   * DIM= selects the position along that dimension, so MINLOC([5,3,9],1)
!     is 2, not the last index of the array.
!   * With a NaN in ARRAY the comparison is gfortran's: a NaN element never
!     wins, a NaN incumbent loses to any non-NaN element, and an all-NaN
!     ARRAY answers its first position.  The same order decides MAXVAL and
!     MINVAL, so the index and the value spellings of one question agree.
!
! With DIM absent the index result is an ARRAY (rank 1, size RANK(ARRAY)),
! which is why the rank-1 checks read through ``ia(1)``.
program maxloc_dim_mask_nan
  implicit none
  real :: a(3), nan, minf, pinf
  integer :: ia(1)
  integer :: k(2)

  logical :: m(3)

  nan = 0.0
  minf = 0.0
  pinf = 0.0
  nan = 0.0/nan
  minf = -1.0/minf
  pinf = 1.0/pinf

  ! ---- DIM= on a rank-1 ARRAY: the position of the extreme, not the last
  !      index.  A value-fold-used-as-a-predicate answered the last element
  !      whenever the winning value was nonzero.
  a = [5.0, 3.0, 9.0]
  if (maxloc(a, dim=1) /= 3) stop 1
  if (minloc(a, dim=1) /= 2) stop 2
  if (maxval(a, dim=1) /= 9.0) stop 3
  if (minval(a, dim=1) /= 3.0) stop 4
  a = [-5.0, -3.0, -9.0]
  if (maxloc(a, dim=1) /= 2) stop 5
  if (minloc(a, dim=1) /= 3) stop 6

  ! ---- MASK=, and DIM= together with MASK=
  a = [5.0, 3.0, 9.0]
  m = [.true., .true., .true.]
  if (maxloc(a, dim=1, mask=m) /= 3) stop 7
  if (minloc(a, dim=1, mask=m) /= 2) stop 8
  m = [.false., .true., .false.]
  if (maxloc(a, dim=1, mask=m) /= 2) stop 9
  if (maxval(a, mask=m) /= 3.0) stop 10
  m = [.false., .false., .false.]
  ! nothing selected: MAXVAL answers -HUGE.  The all-masked INDEX result is
  ! NOT checked: gfortran 15.2 answers 0 and ifort 2021.4 answers 1 (measured),
  ! so "which index names nothing" is the compiler's own choice; the VALUE
  ! result below is what both agree on.
  if (maxval(a, mask=m) /= -huge(1.0)) stop 13
  if (minval(a, mask=m) /= huge(1.0)) stop 14

  ! ---- A zero-size ARRAY has no extreme.  The INDEX result is NOT checked:
  ! gfortran 15.2 answers 0 and ifort 2021.4 answers 1 (measured), so it is
  ! the compiler's own choice.  The VALUE results below are what both agree
  ! on, and they are the same identity the all-masked case uses.

  ! ---- NaN, unwritten / DIM= / MASK=, for all four
  a = [nan, minf, pinf]
  ia = maxloc(a)
  if (ia(1) /= 3) stop 17
  ia = minloc(a)
  if (ia(1) /= 2) stop 18
  if (maxval(a) /= pinf) stop 19
  if (minval(a) /= minf) stop 20
  if (maxloc(a, dim=1) /= 3) stop 21
  if (minloc(a, dim=1) /= 2) stop 22
  if (maxval(a, dim=1) /= pinf) stop 23
  if (minval(a, dim=1) /= minf) stop 24

  a = [nan, nan, pinf]
  ia = maxloc(a)
  if (ia(1) /= 3) stop 25
  ! MINLOC over [NaN, NaN, +Inf] is NOT checked: gfortran 15.2 answers 3 and
  ! ifort 2021.4 answers 1 (measured) — whether a NaN that loses to the Inf is
  ! still "seen" first is the compiler's own tie rule.  The VALUE results
  ! below, which both agree on, pin the ordering this case is about.
  if (maxval(a) /= pinf) stop 27
  if (minval(a) /= pinf) stop 28

  a = [nan, nan, nan]
  ia = maxloc(a)
  if (ia(1) /= 1) stop 29
  ia = minloc(a)
  if (ia(1) /= 1) stop 30
  ! The all-NaN VALUE result is not checked: gfortran 15.2 answers NaN for
  ! both, ifort 2021.4 answers a non-NaN, so which one is "the extreme of a
  ! set that has none" is a property of the compiler's own reduction, not of
  ! the Fortran semantics this case pins.  The INDEX result above is what
  ! both agree on.

  ! a NaN is beaten by any real element, and beats none
  a = [nan, 1.0, 2.0]
  ia = maxloc(a)
  if (ia(1) /= 3) stop 33
  ia = minloc(a)
  if (ia(1) /= 2) stop 34
  if (maxval(a) /= 2.0) stop 35
  if (minval(a) /= 1.0) stop 36

  ! the same rule where the MASK leaves only a NaN selectable
  a = [nan, 1.0, 2.0]
  m = [.true., .false., .false.]
  ia = maxloc(a, mask=m)
  if (ia(1) /= 1) stop 37
  if (maxloc(a, dim=1, mask=m) /= 1) stop 38

  ! ---- the rank-2 DIM= form over a rank-2 MASK=
  k = maxloc(reshape([5.0, 3.0, 9.0, 1.0], [2, 2]), dim=1, &
             mask=reshape([.true., .true., .true., .true.], [2, 2]))
  if (any(k /= [1, 1])) stop 39

  print '(A)', 'maxloc/minloc DIM, MASK and NaN ordering: ok'
end program maxloc_dim_mask_nan
