! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transfer_resolve_4.f90
! Red: CONVERT_FAIL -- cluster unresolved-name-H007
! Root cause (triage): a name resolves to no symbol in the scoped table
! (H007)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/47034
!
! Contributed by James Van Buskirk
!
subroutine james
   use iso_c_binding
   type(C_PTR), parameter :: p1 = &
   transfer(32512_C_INTPTR_T,C_NULL_PTR)
   integer(C_INTPTR_T), parameter :: n1 = transfer(p1,0_C_INTPTR_T)
end
