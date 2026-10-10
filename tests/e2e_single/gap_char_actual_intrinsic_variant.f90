! gap_char_actual_intrinsic (variant) - companion of
! tests/e2e_single/gap_char_actual_intrinsic.f90, same root cause, but it
! pins the SIBLING members of the same family and, more importantly, pins the
! boundary a proxy fix would cross.
!
! Root cause (measured, see the header of the primary case):
!   `ExprTypeResolutionPass._call_type` types only the CHARACTER-valued
!   intrinsics whose emitted REPRESENTATION is a string object
!   (CHARACTER_RESULT_INTRINSICS = TRIM/ADJUSTL/ADJUSTR).  CHAR/ACHAR
!   (`static_cast<char>`) and REPEAT (no runtime mapping) are left untyped,
!   so when such a call is the actual that discriminates a GENERIC type-bound
!   reference, `select_generic_target` cannot prove it matches the CHARACTER
!   dummy, no candidate is selected and the reference stays None -> H008.
!   All three are CHARACTER per the standard (F2018 16.9.8 / 16.9.42 /
!   16.9.163).
!
! What this variant adds over the primary case - each site is its OWN module
! procedure so the H008 diagnostic names the unit that failed:
!
!   * v_char / v_repeat - the sibling members of the untyped family
!     (previously only ACHAR was covered).                    -> FAIL today
!
!   * v_scalar_char - a CHARACTER-valued intrinsic used OUTSIDE any generic
!     reference (assigned to a CHARACTER variable and printed).  This is the
!     CONTROL that separates a real fix from the tempting proxy: adding
!     CHAR/ACHAR/REPEAT to `CHARACTER_RESULT_INTRINSICS` would make the
!     generic dispatch succeed, but it claims the call's value is a string
!     OBJECT, and the assignment path would then emit
!     `static_cast<char>(i).data()` - uncompilable C++ (the failure mode the
!     docstring of that set records: "Overstating it is worse than the H008
!     that names the gap").  Measured today: this control PASSES; a fix that
!     only widens the set must break it, so the case still fails and the
!     proxy is refuted.                                       -> PASS today
!
!   * v_trim_control - TRIM as the discriminating actual: PASSES today (TRIM
!     is typed).  The failure is not "any CHARACTER-valued intrinsic", it is
!     exactly the ones the representation rule has not answered.
!                                                             -> PASS today
!
! Fortran:  PASS (prints: "a", "x=x", "tab=", "r=aa"; exit 0)
! alforce:  FAIL (error[H008]: units V_CHAR / V_REPEAT contain an untyped
!                 expression (HirMemberAccess)
!                 -> generator error, no .cpp produced)

module gap_char_actual_intrinsic_variant_mod
  implicit none
  private
  public :: putter, v_scalar_char, v_trim_control, v_char, v_repeat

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

  ! CONTROL: the intrinsic's result used as a single CHARACTER value, never
  ! as a string object.  A fix that merely widens CHARACTER_RESULT_INTRINSICS
  ! must break this path.
  subroutine v_scalar_char
    implicit none
    character :: c
    c = achar(97)
    write(*,'(A)') c
  end subroutine v_scalar_char

  ! CONTROL: TRIM is typed today, so this dispatch succeeds.
  subroutine v_trim_control
    implicit none
    type(putter) :: p
    character(len=4) :: b
    b = 'x'
    call p%put('x', trim(b))
  end subroutine v_trim_control

  ! The gap: CHAR / REPEAT as the discriminating actual.
  subroutine v_char
    implicit none
    type(putter) :: p
    call p%put('tab', char(9))
  end subroutine v_char

  ! The gap: the same for REPEAT.
  subroutine v_repeat
    implicit none
    type(putter) :: p
    call p%put('r', repeat('a', 2))
  end subroutine v_repeat

end module gap_char_actual_intrinsic_variant_mod

program gap_char_actual_intrinsic_variant
  use gap_char_actual_intrinsic_variant_mod
  implicit none

  call v_scalar_char()   ! a
  call v_trim_control()  ! x=x
  call v_char()          ! tab=<tab>
  call v_repeat()        ! r=aa

end program gap_char_actual_intrinsic_variant
