! gap_spacing_intrinsic.f90
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_sub_module.f90
!         (root_dup_tol L2520: spacing(max(abs(x1),abs(x2)));
!          get_temp_x_for_extrap L6852: tmax - 2.0_wp*spacing(tmax))
! Siblings: benchmark/026-bspline-fortran/bspline-fortran/test/bspline_regression_test.f90
!           (L171, L196, L205, L206, L447, L473: spacing(3.0_wp), spacing(1.0_wp))
! Failure: BUILD_FAIL — error: 'SPACING' was not declared in this scope
! Root cause: SPACING is listed in src/alforce/passes/implicit_entity.py and
!   src/alforce/passes/_const_types.py, so HIR recognizes it as an intrinsic,
!   but it is missing from src/alforce/intrinsics.py (FORTRAN_INTRINSIC_TO_C,
!   ELEMENTAL_INTRINSICS, OPERAND_TYPE_INTRINSICS) and src/alforce/runtime/intrinsics.h
!   (no f2c::spacing overloads), so lowering emits bare SPACING(...).
! Fortran: PASS (gfortran/ifort x i4/i8)
! alforce: FAIL (BUILD_FAIL)

program gap_spacing_intrinsic
  implicit none
  integer, parameter :: sp = kind(1.0)
  integer, parameter :: dp = kind(1.0d0)

  real(sp) :: sx1, sx3, sx0
  real(dp) :: dx1, dx3, dxh, dx0, tol, xt
  real(dp) :: arr(3), sarr(3)
  integer :: nbad

  nbad = 0

  ! 1. Single-precision SPACING: normal positive, non-power-of-two, zero
  sx1 = 1.0_sp
  sx3 = 3.0_sp
  sx0 = 0.0_sp
  if (spacing(sx1) /= epsilon(1.0_sp)) nbad = nbad + 1
  if (spacing(sx3) /= 2.0_sp * epsilon(1.0_sp)) nbad = nbad + 1
  if (spacing(-sx3) /= 2.0_sp * epsilon(1.0_sp)) nbad = nbad + 1
  if (spacing(sx0) /= tiny(0.0_sp)) nbad = nbad + 1
  print *, 'sp_ok     :', spacing(sx1) == epsilon(1.0_sp) .and. &
                         spacing(sx3) == 2.0_sp * epsilon(1.0_sp) .and. &
                         spacing(-sx3) == 2.0_sp * epsilon(1.0_sp) .and. &
                         spacing(sx0) == tiny(0.0_sp)

  ! 2. Double-precision SPACING: literals, variables, sign independence, zero
  dx1 = 1.0_dp
  dx3 = 3.0_dp
  dxh = 0.5_dp
  dx0 = 0.0_dp
  if (spacing(1.0_dp) /= epsilon(1.0_dp)) nbad = nbad + 1
  if (spacing(3.0_dp) /= 2.0_dp * epsilon(1.0_dp)) nbad = nbad + 1
  if (spacing(dx1) /= epsilon(1.0_dp)) nbad = nbad + 1
  if (spacing(-dx3) /= 2.0_dp * epsilon(1.0_dp)) nbad = nbad + 1
  if (spacing(dxh) /= 0.5_dp * epsilon(1.0_dp)) nbad = nbad + 1
  if (spacing(dx0) /= tiny(0.0_dp)) nbad = nbad + 1
  print *, 'dp_ok     :', spacing(dx1) == epsilon(1.0_dp) .and. &
                         spacing(-dx3) == 2.0_dp * epsilon(1.0_dp) .and. &
                         spacing(dxh) == 0.5_dp * epsilon(1.0_dp) .and. &
                         spacing(dx0) == tiny(0.0_dp)

  ! 3. Production pattern from root_dup_tol (bspline_sub_module.f90:2520)
  tol = root_dup_tol(-3.0_dp, 1.0_dp)
  if (tol /= 2.0_dp * epsilon(1.0_dp)) nbad = nbad + 1
  print *, 'expr_ok   :', tol == 2.0_dp * epsilon(1.0_dp)

  ! 4. Production pattern from get_temp_x_for_extrap (bspline_sub_module.f90:6852)
  xt = clamp_upper_extrap(5.0_dp, 3.0_dp)
  if (xt >= 3.0_dp .or. (3.0_dp - xt) /= 4.0_dp * epsilon(1.0_dp)) nbad = nbad + 1
  print *, 'extrap_ok :', xt < 3.0_dp .and. (3.0_dp - xt) == 4.0_dp * epsilon(1.0_dp)

  ! 5. Elemental array form (F2018 16.9.180)
  arr = [1.0_dp, 2.0_dp, -4.0_dp]
  sarr = spacing(arr)
  if (sarr(1) /= epsilon(1.0_dp) .or. &
      sarr(2) /= 2.0_dp * epsilon(1.0_dp) .or. &
      sarr(3) /= 4.0_dp * epsilon(1.0_dp)) nbad = nbad + 1
  print *, 'array_ok  :', sarr(1) == epsilon(1.0_dp) .and. &
                         sarr(2) == 2.0_dp * epsilon(1.0_dp) .and. &
                         sarr(3) == 4.0_dp * epsilon(1.0_dp)

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
    stop 1
  end if

contains

  pure function root_dup_tol(x1, x2) result(r)
    real(dp), intent(in) :: x1, x2
    real(dp) :: r
    r = spacing(max(abs(x1), abs(x2)))
  end function root_dup_tol

  pure function clamp_upper_extrap(x, tmax) result(r)
    real(dp), intent(in) :: x, tmax
    real(dp) :: r
    if (x > tmax) then
      r = tmax - 2.0_dp * spacing(tmax)
    else
      r = x
    end if
  end function clamp_upper_extrap

end program gap_spacing_intrinsic
