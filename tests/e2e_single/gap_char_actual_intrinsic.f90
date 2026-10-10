! Originating production failure:
!   corpus 016-json-fortran, stem test/jf_test_02.F90, state F2C_FAIL
!   error[H008]: unit 'TEST_2' contains an untyped expression
!                (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran):
!   test/jf_test_02.F90:165  call json%add(inp, 'bspace', achar(8,kind=json_CK))
!     `add` is a GENERIC type-bound binding (json_value_module.F90:347), and
!     the specific it reaches is chosen by the TYPE of the third actual:
!     json_value_add_real / _integer / _logical / _string all take the same
!     first two dummies (json_value, CHARACTER), so only that third actual
!     tells them apart (F2018 15.5.2.4).
!     Measured on that site (replayed with the pipeline's own command, only
!     the output dir changed): with the third actual a plain literal or a
!     `trim(...)` the reference TYPES fine; with `achar(8,kind=json_CK)` this
!     site stays untyped -> H008.  The same replay shows 20 further untyped
!     `HirMemberAccess` nodes in unit TEST_2 (18 statements, one of them
!     carrying three); their shape is the same reference, so this minimal
!     case pins the actual-side cause rather than counting those sites.
!
! Minimal core (one file, no USE, no cross-module dependency):
!   a CHARACTER-valued intrinsic (CHAR/ACHAR/REPEAT) is passed as the actual
!   that discriminates a GENERIC type-bound reference.  The intrinsic's
!   result type is a semantic fact the standard fixes (F2018 16.9.42 /
!   16.9.8 / 16.9.163 - all CHARACTER), but ExprTypeResolutionPass leaves the
!   call's cpp_type None, so the dispatcher (`select_generic_target` ->
!   `_params_match`) can never prove the actual matches a CHARACTER dummy and
!   NO candidate is selected: the reference itself stays None -> H008.
!
! Narrowed by experiment (each line measured with the pipeline, one unit per
! subroutine so the failing unit is named in the diagnostic):
!   * `p%put('k', 'lit')`            (literal CHARACTER actual)   -> PASS
!   * `p%put('k', achar(9))`         (ACHAR actual)               -> FAIL
!   * `p%put('k', char(9))`          (CHAR actual)                -> FAIL
!   * `p%put('k', repeat('a',2))`    (REPEAT actual)              -> FAIL
!   * `p%put('k', trim(b))`          (TRIM actual)                -> PASS
!   * `p%put('k', trim(achar(9)))`   (TRIM wrapping ACHAR)        -> PASS
!   * `c = achar(97)` outside any generic reference                -> PASS
!   => failure iff the DISCRIMINATING actual is one of the CHARACTER-valued
!      intrinsics whose emitted representation is not a string OBJECT -
!      CHAR/ACHAR (`static_cast<char>`, intrinsics.py:322) and REPEAT (no
!      mapping).  TRIM/ADJUSTL are already typed
!      (`CHARACTER_RESULT_INTRINSICS`, intrinsics.py:179); the docstring there
!      records this exact boundary: adding CHAR/ACHAR/REPEAT to that set
!      would claim a string-object representation they do not have ("an entry
!      here orders that representation"), so the answer is a result TYPE, not
!      membership.
!
! Semantic authority: an intrinsic's result type is fixed by the standard
!   (F2018 16.9) and is a semantic fact, not a runtime-domain one - the same
!   argument the TRIM family was typed on.  The KIND of CHAR/ACHAR/REPEAT is
!   the caller's KIND selector (default CHARACTER here), which is part of the
!   identity the generic matcher compares.
!
! Fortran:  PASS (prints tab=, n=7, s=lit; exit 0)
! alforce:  FAIL (error[H008] x1: unit 'gap_char_actual_intrinsic' contains an
!                 untyped expression (HirMemberAccess):
!                 ExprTypeResolutionPass left cpp_type=None
!                 -> generator error, no .cpp produced)

module gap_char_actual_intrinsic_mod
  implicit none
  private
  public :: putter

  type :: putter
  contains
    procedure :: put_text
    procedure :: put_integer
    generic, public :: put => put_text, put_integer
  end type putter

contains

  subroutine put_text(self, name, val)
    class(putter), intent(in) :: self
    character(len=*), intent(in) :: name, val
    write(*,'(A,"=",A)') trim(name), val
  end subroutine put_text

  subroutine put_integer(self, name, val)
    class(putter), intent(in) :: self
    character(len=*), intent(in) :: name
    integer, intent(in) :: val
    write(*,'(A,"=",I0)') trim(name), val
  end subroutine put_integer

end module gap_char_actual_intrinsic_mod

program gap_char_actual_intrinsic
  use gap_char_actual_intrinsic_mod
  implicit none
  type(putter) :: p

  call p%put('n', 7)          ! INTEGER actual      -> put_integer
  call p%put('s', 'lit')      ! literal CHARACTER   -> put_text (control)
  call p%put('tab', achar(9)) ! ACHAR result is CHARACTER -> put_text
  !                           !   ^ the discriminating actual (F2018 15.5.2.4)

end program gap_char_actual_intrinsic
