! Discriminating variant for gap_module_use_rename_unresolved — the CHAIN case.
!
! gap_module_use_rename_unresolved_variant covers a single re-exporting module
! (kinds -> facade -> program), which a fix that only recognises ONE level of
! re-export can still turn green.  This case adds a THIRD module and renames on
! BOTH hops (``kinds -> gf2 -> gf1 -> program``), so the alias must keep
! travelling to the module that actually DECLARES the constant:
!
!   gk2 declares k2/f2/n2; gf2 renames them (jk2/jf2/jn2); gf1 renames them
!   again (myk/myf/myn); the program consumes myk/myf/myn in three positions —
!   a KIND selector (``real(myk)``), a CHARACTER length (``character(len=myn)``)
!   and expression operands.
!
! A one-level flattening stops at gf2: the program would bind the name to
! gf2's spelling (jk2/jf2/jn2), which is not a symbol anywhere, and the
! declaration/reference resolves to nothing.  Reaching the VALUE requires the
! general rule — use association makes a USEd module's ACCESSIBLE names
! importable, and a name a module obtained by USE denotes the entity the module
! at the END of the chain declares.
!
! Fortran: PASS (gfortran/ifort, i4 and i8) — prints the three lines below.

module gk2
    implicit none
    integer, parameter, public :: k2 = 4
    real, parameter, public :: f2 = 1.5
    integer, parameter, public :: n2 = 5
end module gk2

module gf2
    use gk2, only: jk2 => k2, jf2 => f2, jn2 => n2
    implicit none
end module gf2

module gf1
    use gf2, only: myk => jk2, myf => jf2, myn => jn2
    implicit none
end module gf1

program gap_module_use_rename_unresolved_chain_variant
    use gf1
    implicit none
    real(myk) :: x
    character(len=myn) :: buf

    x = myf
    buf = 'ab'
    write(*,'(A,F5.2)') 'scaled  = ', myf
    write(*,'(A,F5.2)') 'doubled = ', myf * 2.0
    write(*,'(A,I0)')   'sized   = ', len(buf)
end program gap_module_use_rename_unresolved_chain_variant
