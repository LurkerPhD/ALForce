! Discriminating variant for gap_generic_interface_transitive_use.
!
! The primary case is about reach: a generic declared one USE hop beyond the
! module the caller names.  A fix that follows the USE chain but keeps
! treating a USE as importing EVERYTHING the reached modules declare passes
! the primary case and is still wrong: use association carries a NAME, and an
! ONLY list with a rename rebinds it (F2018 11.2.2).  Here the caller reaches
! the specific only through
!
!     use gap_gir_spec_mod, only: mygen => gen
!
! so (a) the generic is reachable ONLY under the local spelling ``mygen``, and
! (b) the spelling the call site writes is not the declared one.  A
! transitive-but-rename-blind fix leaves ``mygen`` unresolved (the emitted
! C++ names a symbol that does not exist), and one that ignores the ONLY list
! would additionally be entitled to resolve names it was never given.
!
! The generic is genuinely generic (INTEGER vs REAL dummy), so it cannot be
! satisfied by naming one specific by hand.
!
! Fortran: PASS (gfortran, i4 and i8: prints mygen=42 / SELF-CHECK PASS)
! alforce: FAIL before the fix (error[H008], no .cpp produced)

module gap_gir_spec_mod
  implicit none
  private
  public :: gen
  interface gen
    module procedure gen_i, gen_r
  end interface
contains
  function gen_i(k) result(v)
    integer, intent(in) :: k
    integer :: v
    v = k + 1
  end function gen_i
  function gen_r(x) result(v)
    real, intent(in) :: x
    real :: v
    v = x + 1.0
  end function gen_r
end module gap_gir_spec_mod

module gap_gir_facade_mod
  use gap_gir_spec_mod
  implicit none
  public
end module gap_gir_facade_mod

program gap_generic_interface_transitive_use_rename_variant
  use gap_gir_facade_mod, only: mygen => gen
  implicit none
  integer :: r

  r = mygen(41)

  write (*, '(A,I0)') 'mygen=', r
  if (r == 42) then
     write (*, '(A)') 'SELF-CHECK PASS'
  else
     write (*, '(A)') 'SELF-CHECK FAIL'
  end if
end program gap_generic_interface_transitive_use_rename_variant
