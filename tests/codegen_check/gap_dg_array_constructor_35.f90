! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / array_constructor_35.f90
! Red: CONVERT_FAIL -- cluster unresolved-name-H007
! Root cause (triage): a name resolves to no symbol in the scoped table
! (H007)
! ------------------------------------------------------------------------

! { dg-do compile }
!
! The constructor is materialised from the implied-do and the do-variable
! ``i`` stays an ordinary loop variable (the bogus "not a constant
! expression" rejection is what the case is about), so the emitted form must
! carry the generator and the structure constructor it produces.
! CHECK: HAS f2c::ac_values<dd>(
! CHECK[I4]: HAS f2c::ido(1, 2, [=](f2c_i4 i){ return dd{i}; })
! CHECK[I8]: HAS f2c::ido(1, 2, [=](f2c_i8 i){ return dd{i}; })
!
! PR42999  bogus error: Parameter 'i' at (1) has not been declared
! or is a variable, which does not reduce to a constant expression
 TYPE DD
  INTEGER :: I
 END TYPE DD
 TYPE(DD) :: X(2)=(/(DD(I),I=1,2)/)
 END

