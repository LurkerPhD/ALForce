! gap_trim_incomplete_overloads.f90 — TRIM() has no overload for the CHARACTER
! representations that ADJUSTL()/ADJUSTR() now produce.
!
! Provenance (016-json-fortran, full-C++ sweep baseline — the FIRST time the
! whole corpus is built as C++; f2c_log/baseline.log, HEAD 555c31f6):
!
!   * src/json_string_utilities.F90:208  (real_to_string)
!         character(len=*),intent(inout) :: str
!         str = quotation_mark // trim(adjustl(str)) // quotation_mark
!         -> adjustl returns std::string -> ``trim(std::string)``   8x
!   * src/json_value_module.F90  (json_value_set_string / _set_logical ...)
!         trim(adjustl(<len=* dummy>)(...)) on a substring of the view
!         -> ``trim(f2c::substr_proxy<f2c::fstring_view>)``          9x
!   * src/json_string_utilities.F90:474  (compact_real_string)
!         character(len=len(str)) :: significand
!         str = trim(adjustl(significand(1:sig_trim))) // ...
!         -> ``trim(f2c::substr_proxy<f2c::fstring_dyn>)``           1x
!
! Root-cause shape: ``src/runtime/fortran_string.h`` enumerates the whole set
! of runtime CHARACTER types for TRIM —
!     trim(const fstring_view&)    (line 3140)
!     trim(const fstring_dyn&)     (line 3143)
!     trim(const fortran_char&)    (line 3146)
!     template<N> trim(const fstring<N>&)                                   (3150)
!     trim(common_ref<fstring<N>>)  (common.h:1406)
! — but NOT ``std::string``.  ADJUSTL/ADJUSTR were just given their missing
! fstring_view/fstring_dyn/fortran_char overloads (gap_adjustl_view_receiver,
! commit 5d17d05d), and every one of those three returns ``std::string``; the
! substring proxy hands its value over as ``std::string`` everywhere else too.
! So the very first CHARACTER a TRIM() receives from those sources has no
! overload:
!     error: no matching function for call to 'trim(std::string)'
!     error: no matching function for call to 'trim(f2c::substr_proxy<...>)'
! A fixed-length local (f2c::fstring<N>) is the control that compiles either
! way, so the gap is not "TRIM is unsupported" but "TRIM is missing a
! representation that its own sibling intrinsics return".
!
! Discriminating axis = the TRIM ARGUMENT TYPE.  All three failing argument
! shapes are exercised so that a fix covering only one still fails this case.
!
! Fortran:  PASS (prints " PASS", exit 0)
! alforce:  FAIL (BUILD_FAIL)
program gap_trim_incomplete_overloads
  implicit none
  character(len=:), allocatable :: s
  character(len=8)              :: fixed
  integer                       :: nbad

  nbad = 0

  ! (1) TRIM of a value ADJUSTL() produced from a non-owning receiver:
  !     f2c::adjustl(fstring_view) -> std::string -> trim(std::string)
  s = '   abc   '
  call trim_after_adjustl(s, nbad)

  ! (2) TRIM of a substring of an assumed-length dummy:
  !     trim(substr_proxy<fstring_view>)
  call trim_slice_view(s, nbad)

  ! (3) TRIM of a substring of an automatic-length local (the length is the
  !     dummy's, exactly as json-fortran's `significand`):
  !     trim(substr_proxy<fstring_dyn>)
  s = 'abcdef'
  call trim_slice_auto(s, nbad)

  ! (4) control — a fixed-length local lowers to f2c::fstring<8>, which TRIM
  !     already accepts, so it compiles today and is not part of the gap.
  fixed = 'abcd    '
  if (trim(fixed) /= 'abcd') nbad = nbad + 1

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if

contains

  subroutine trim_after_adjustl(str, nbad)
    character(len=*), intent(inout) :: str
    integer,          intent(inout) :: nbad
    str = trim(adjustl(str))
    if (str /= 'abc') nbad = nbad + 1
  end subroutine trim_after_adjustl

  subroutine trim_slice_view(str, nbad)
    character(len=*), intent(in)    :: str
    integer,          intent(inout) :: nbad
    if (trim(str(1:3)) /= 'abc') nbad = nbad + 1
  end subroutine trim_slice_view

  subroutine trim_slice_auto(str, nbad)
    character(len=*), intent(in)    :: str
    character(len=len(str))         :: sig
    integer,          intent(inout) :: nbad
    sig = str
    if (trim(sig(1:3)) /= 'abc') nbad = nbad + 1
  end subroutine trim_slice_auto

end program gap_trim_incomplete_overloads
