! gap_local_param_array_implied_do_undeclared_shape_variant — a discriminating
! variant of gap_local_param_array_implied_do_undeclared, aimed at the RUNTIME
! half of that defect (the base fixture's variant covers the constant-fold half).
!
! The defect: a CHARACTER array compared with one CHARACTER — the everyday
! ``any(c == hex)`` of ``valid_json_hex`` — had NO overload.  Every scalar
! comparison overload was gated on ``std::is_arithmetic_v<S>``, so a
! substring (``substr_proxy``), an ``fstring`` and a native assumed-shape
! dummy's element all fell outside every candidate.
!
! This fixture exists to reject the PROXY fix, which is a name/class-specific
! overload — ``operator==(const substr_proxy<...>&, const arr<...>&)`` — that
! makes the base fixture compile:
!
!  * the SAME comparison is exercised on THREE different C++ shapes of the
!    array operand.  The base fixture only ever compares against a converted
!    ``f2c::arr`` (a PARAMETER array, emitted as a raw C array); here the
!    right operand is (a) that array, (b) a ``character(len=1) :: v(:)``
!    assumed-shape DUMMY — bound as the compiler descriptor
!    (``f2c::fortran_array``) and materialized through ``to_arr()`` — and
!    (c) a section of a local array (``arrs_section``).  A fix keyed on one
!    array class leaves the other two without a candidate;
!
!  * BOTH operand orders are asserted, so a one-sided overload fails
!    (``c == v`` and ``v == c`` are the same relation, and the generator
!    writes whichever the source wrote);
!
!  * the SCALAR operand is likewise not always the same C++ type: a substring
!    of a variable (``substr_proxy``), a whole ``character(len=1)`` variable
!    (``fstring<1>``), and the element read back out of an array.
!
!  * ``!=`` is asserted too, so a fix that supplies only ``==`` fails.
!
!  * the ARRAY side is a PARAMETER array whose initializer is an ac-implied-do
!    (``[ (achar(i), i=65,67) ]``) at every use site, so the value being
!    compared is the folded constant: a fix that makes the declaration appear
!    without producing the right characters fails here as well.
!
! Fortran:  PASS (gfortran and ifort, -i4 and -i8: compile, run, exit 0)
! alforce:  PASS (the compared elements come from the constant fold and the
!           comparison resolves for every array shape)

module gap_implied_do_param_shape_variant_mod
  implicit none
contains

  ! An assumed-shape CHARACTER(1) dummy: a DIFFERENT C++ array type from the
  ! PARAMETER array the caller passes (the compiler descriptor, materialized
  ! through the runtime's to_arr() hook).
  logical function any_eq_scalar_left(v, c) result(f)
    character(len=1), dimension(:), intent(in) :: v
    character(len=1), intent(in) :: c
    f = any(c == v)
  end function any_eq_scalar_left

  logical function any_eq_scalar_right(v, c) result(f)
    character(len=1), dimension(:), intent(in) :: v
    character(len=1), intent(in) :: c
    f = any(v == c)
  end function any_eq_scalar_right

  logical function any_ne_scalar_right(v, c) result(f)
    character(len=1), dimension(:), intent(in) :: v
    character(len=1), intent(in) :: c
    f = any(v /= c)
  end function any_ne_scalar_right

end module gap_implied_do_param_shape_variant_mod

program gap_local_param_array_implied_do_undeclared_shape_variant
  use gap_implied_do_param_shape_variant_mod
  implicit none
  integer :: fails
  integer :: i
  character(len=4) :: s
  character(len=1) :: c
  character(len=1) :: local(3)
  ! The constant being compared, folded from an ac-implied-do at every use.
  character(len=1), parameter, dimension(3) :: hex = [ (achar(i), i=65,67) ]

  fails = 0
  s = 'xAx'
  c = 'B'
  do i = 1, 3
    local(i) = hex(i)
  end do

  ! ── (1) the corpus shape: a SUBSTRING against the constant array ──
  if (.not. any(s(2:2) == hex)) then
    write(*,'(A)') 'substring == array: wrong'; fails = fails + 1
  end if
  if (any(s(1:1) == hex)) then
    write(*,'(A)') 'substring == array: false positive'; fails = fails + 1
  end if
  if (.not. any(hex == s(2:2))) then
    write(*,'(A)') 'array == substring: wrong'; fails = fails + 1
  end if
  if (.not. any(s(1:1) /= hex)) then
    write(*,'(A)') 'substring /= array: wrong'; fails = fails + 1
  end if

  ! ── (2) a whole CHARACTER(1) VARIABLE against the constant array ──
  if (.not. any(c == hex)) then
    write(*,'(A)') 'scalar == array: wrong'; fails = fails + 1
  end if
  if (.not. any(hex == c)) then
    write(*,'(A)') 'array == scalar: wrong'; fails = fails + 1
  end if
  c = 'Z'
  if (any(c == hex)) then
    write(*,'(A)') 'scalar == array: false positive'; fails = fails + 1
  end if
  if (.not. any(hex /= c)) then
    write(*,'(A)') 'array /= scalar: wrong'; fails = fails + 1
  end if

  ! ── (3) an ASSUMED-SHAPE dummy (another C++ array shape), both orders ──
  c = 'C'
  if (.not. any_eq_scalar_left(local, c)) then
    write(*,'(A)') 'assumed-shape scalar == array: wrong'; fails = fails + 1
  end if
  if (.not. any_eq_scalar_right(local, c)) then
    write(*,'(A)') 'assumed-shape array == scalar: wrong'; fails = fails + 1
  end if
  if (any_eq_scalar_right(local, 'Q')) then
    write(*,'(A)') 'assumed-shape: false positive'; fails = fails + 1
  end if
  if (.not. any_ne_scalar_right(local, 'Q')) then
    write(*,'(A)') 'assumed-shape array /= scalar: wrong'; fails = fails + 1
  end if

  ! ── (4) a SECTION of a local array (a third array shape) ──
  if (.not. any(local(1:2) == 'A')) then
    write(*,'(A)') 'section == scalar: wrong'; fails = fails + 1
  end if
  if (any(local(2:3) == 'A')) then
    write(*,'(A)') 'section == scalar: false positive'; fails = fails + 1
  end if
  if (.not. any('B' == local(2:3))) then
    write(*,'(A)') 'scalar == section: wrong'; fails = fails + 1
  end if

  if (fails == 0) then
    write(*,'(A)') 'gap_local_param_array_implied_do_undeclared_shape_variant: PASS'
  else
    write(*,'(A,I0)') 'gap_local_param_array_implied_do_undeclared_shape_variant: FAIL count=', fails
    call exit(1)
  end if
end program gap_local_param_array_implied_do_undeclared_shape_variant
