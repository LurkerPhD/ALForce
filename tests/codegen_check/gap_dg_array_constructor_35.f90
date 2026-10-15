! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_constructor_35.f90
! Red: CONVERT_FAIL -- cluster unresolved-name-H007
! Root cause (triage): a name resolves to no symbol in the scoped table
! (H007)
! ------------------------------------------------------------------------

! { dg-do compile }
! PR42999  bogus error: Parameter 'i' at (1) has not been declared
! or is a variable, which does not reduce to a constant expression
 TYPE DD
  INTEGER :: I
 END TYPE DD
 TYPE(DD) :: X(2)=(/(DD(I),I=1,2)/)
 END

