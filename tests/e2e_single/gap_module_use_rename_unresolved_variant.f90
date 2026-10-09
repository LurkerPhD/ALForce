! Discriminating variant for gap_module_use_rename_unresolved.
!
! The base case exercises ONE consumer position with a CHARACTER-KIND constant,
! so it can be turned green by two proxy fixes that do not fix the mechanism:
!
!   * a special case for SELECTED_CHAR_KIND (or for character kinds) in the
!     constant evaluator, which leaves every other re-exported constant
!     without a value;
!   * a special case for the single consumer position it fails in, which
!     leaves the same alias unresolved wherever else it is written.
!
! This variant removes both escape hatches:
!   * the re-exported constants are a REAL and an INTEGER — there is no
!     character kind and no SELECTED_CHAR_KIND call anywhere, so a
!     character-kind special case is dead code here;
!   * they are renamed on BOTH hops (kinds -> facade -> program), so an
!     import that carries only the facade's own spelling is not enough;
!   * they are consumed in three different positions — a KIND selector of a
!     declaration (``real(gp)``), a CHARACTER length of a declaration
!     (``character(len=gv_n)``), and expression operands (a WRITE list and an
!     arithmetic operand) — so fixing one consumer position leaves the others
!     failing to compile or printing a different value.
!
! Reaching the VALUE of ``gv_scale``/``gv_n``/``gp`` therefore requires the
! general rule: use association makes a USEd module's ACCESSIBLE names
! importable, and an alias imported from a re-exporting module denotes what
! that module's own USE bound it to.
!
! Fortran: PASS (gfortran/ifort, i4 and i8) — prints the three lines below.

module gv_kinds
    implicit none
    integer, parameter, public :: gv_prec = 4
    real, parameter, public :: factor = 2.5
    integer, parameter, public :: n = 7
end module gv_kinds

module gv_facade
    use gv_kinds, only: gp => gv_prec, gv_scale => factor, gv_n => n
    implicit none
end module gv_facade

program gap_module_use_rename_unresolved_variant
    use gv_facade
    implicit none
    real(gp) :: x
    character(len=gv_n) :: buf

    x = gv_scale
    buf = 'abc'
    write(*,'(A,F6.2)') 'scaled  = ', gv_scale
    write(*,'(A,F6.2)') 'doubled = ', gv_scale * 2.0
    write(*,'(A,I0)')   'sized   = ', len(buf)
end program gap_module_use_rename_unresolved_variant
