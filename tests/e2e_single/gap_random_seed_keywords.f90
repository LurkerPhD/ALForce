! gap_random_seed_keywords.f90
! Source: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_multi_output_test.f90 (lines 31-34)
! Siblings: bspline_defc_test.f90, bspline_roots_test.f90, bspline_roots_polyroots_test.f90, dbint4_order_test.f90
! Failure: BUILD_FAIL - error: too many arguments to function 'void f2c::random_seed()'
! Root cause: src/alforce/lowering/bound_stmt.py drops RANDOM_SEED keyword names (SIZE/PUT/GET),
!   and src/alforce/runtime/intrinsics.h only declares zero-argument f2c::random_seed().
! Fortran: PASS
! alforce: FAIL (BUILD_FAIL)

program gap_random_seed_keywords
  implicit none
  integer :: nseed, nseed2, i, nbad
  integer, allocatable :: seed(:), saved(:)
  real(kind=8) :: a(10), b(10), c(10), d(10), e(10), x
  logical :: ok_range, any_diff_a, same_ab, diff_da, same_ed, diff_ca

  nbad = 0

  ! 1. SIZE keyword form
  nseed = -1
  call random_seed(size=nseed)
  if (nseed < 1) nbad = nbad + 1
  print *, 'size >= 1 :', nseed >= 1

  ! 2. Positional SIZE form
  nseed2 = -1
  call random_seed(nseed2)
  if (nseed2 /= nseed) nbad = nbad + 1
  print *, 'pos size  :', nseed2 == nseed

  allocate(seed(nseed), saved(nseed))

  ! 3. PUT keyword form and basic uniform draws
  seed = 97
  call random_seed(put=seed)
  ok_range = .true.
  any_diff_a = .false.
  do i = 1, 10
    call random_number(x)
    a(i) = x
    if (x < 0.0_8 .or. x >= 1.0_8) ok_range = .false.
    if (i > 1 .and. x /= a(1)) any_diff_a = .true.
  end do
  if (.not. ok_range) nbad = nbad + 1
  if (.not. any_diff_a) nbad = nbad + 1
  print *, 'in [0,1)  :', ok_range
  print *, 'non-const :', any_diff_a

  ! 4. Reproducibility via PUT with identical seed
  seed = 97
  call random_seed(put=seed)
  same_ab = .true.
  do i = 1, 10
    call random_number(x)
    b(i) = x
    if (b(i) /= a(i)) same_ab = .false.
  end do
  if (.not. same_ab) nbad = nbad + 1
  print *, 'put repro :', same_ab

  ! 5. GET must read current state (not act like PUT) and restore identically via PUT
  saved = 97
  call random_seed(get=saved)
  diff_da = .false.
  do i = 1, 10
    call random_number(x)
    d(i) = x
    if (d(i) /= a(i)) diff_da = .true.
  end do
  do i = 1, 5
    call random_number(x)
  end do
  call random_seed(put=saved)
  same_ed = .true.
  do i = 1, 10
    call random_number(x)
    e(i) = x
    if (e(i) /= d(i)) same_ed = .false.
  end do
  if (.not. diff_da) nbad = nbad + 1
  if (.not. same_ed) nbad = nbad + 1
  print *, 'get != a  :', diff_da
  print *, 'get/put   :', same_ed

  ! 6. Different seed produces a different sequence
  do i = 1, nseed
    seed(i) = 12345 + 1009 * i
  end do
  call random_seed(put=seed)
  diff_ca = .false.
  do i = 1, 10
    call random_number(x)
    c(i) = x
    if (c(i) /= a(i)) diff_ca = .true.
  end do
  if (.not. diff_ca) nbad = nbad + 1
  print *, 'diff seed :', diff_ca

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_random_seed_keywords
