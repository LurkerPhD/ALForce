! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transfer_resolve_2.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘xyz’ was not declared in this scope
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/56079
!
! Contributed by  Thomas Koenig
!
program gar_nichts
   use ISO_C_BINDING
   use ISO_C_BINDING, only: C_PTR
   use ISO_C_BINDING, only: abc => C_PTR
   use ISO_C_BINDING, only: xyz => C_PTR
   type(xyz) nada
   nada = transfer(C_NULL_PTR,nada)
end program gar_nichts
