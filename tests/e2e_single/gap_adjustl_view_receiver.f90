! gap_adjustl_view_receiver.f90 — ADJUSTL() applied to a CHARACTER receiver whose
! C++ type is NOT ``f2c::fstring<N>``.
!
! Provenance (016-json-fortran, full-C++ sweep round 18 / HEAD 44e46472 —
! f2c_log/baseline.log, family ``no matching function for call to
! 'adjustl(f2c::fstring_view&)'`` 7x + ``adjustl(f2c::fortran_char&)`` 1x):
!
!   * src/json_string_utilities.F90:105  (integer_to_string)
!         character(len=*),intent(out) :: str
!         str = adjustl(str)                              -> f2c::fstring_view
!   * src/json_string_utilities.F90:429  (string_to_real)
!         str = adjustl(str)                              -> f2c::fstring_view
!   * src/json_value_module.F90:1155     (json_initialize)
!         me%comment_char = trim(adjustl(comment_char))   -> f2c::fstring_view
!   * src/json_value_module.F90:11051/11076 (json_value_set_string)
!         character(len=:),allocatable :: str
!         if (adjustl_string) str = adjustl(str)           -> f2c::fortran_char
!
! Root-cause shape: ``src/runtime/fortran_string.h`` declares
!     template<size_t N> fstring<N> adjustl(const fstring<N>&)   (line 2018)
!     inline std::string           adjustl(const std::string&)   (line 2063)
!     template<size_t N> fstring<N> adjustl(const common_ref<fstring<N>>&)
!                                                                (common.h:1472)
! i.e. only the OWNING fixed-length and std::string receivers — unlike TRIM(),
! which also has overloads for the non-owning ``fstring_view`` (line 3086) and
! the dynamic ``fortran_char`` (line 3092).  Generated C++ therefore fails:
!     error: no matching function for call to 'adjustl(f2c::fstring_view&)'
!     error: no matching function for call to 'adjustl(f2c::fortran_char&)'
!
! Discriminating axis = the RECEIVER TYPE.  A fixed-length local lowers to
! ``f2c::fstring<N>`` and compiles today (the control below), so the gap is not
! "ADJUSTL is unsupported" but "ADJUSTL has no overload for the non-owning /
! dynamic CHARACTER receivers".  Both failing receiver shapes are exercised so
! that a fix covering only one of them still fails this case.
!
! Fortran:  PASS (prints " PASS", exit 0)
! alforce:  FAIL (BUILD_FAIL)
program gap_adjustl_view_receiver
  implicit none
  character(len=:),allocatable :: dyn
  character(len=8)             :: fixed
  integer                      :: nbad

  nbad = 0

  ! (1) assumed-length CHARACTER dummy receiver -> f2c::fstring_view
  fixed = '   abc'
  call justify_dummy(fixed, nbad)

  ! (2) deferred-length ALLOCATABLE receiver -> f2c::fortran_char
  dyn = '   abc'
  call justify_alloc(dyn, nbad)

  ! (3) control — fixed-length local receiver -> f2c::fstring<8> (works today)
  fixed = '   abc'
  fixed = adjustl(fixed)
  if (fixed /= 'abc') nbad = nbad + 1

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if

contains

  subroutine justify_dummy(s, nbad)
    character(len=*),intent(inout) :: s
    integer,intent(inout)          :: nbad
    s = adjustl(s)
    if (s /= 'abc') nbad = nbad + 1
  end subroutine justify_dummy

  subroutine justify_alloc(s, nbad)
    character(len=:),allocatable,intent(inout) :: s
    integer,intent(inout)                      :: nbad
    s = adjustl(s)
    if (s /= 'abc') nbad = nbad + 1
  end subroutine justify_alloc

end program gap_adjustl_view_receiver
