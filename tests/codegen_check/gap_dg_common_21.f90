! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / common_21.f90
! Red: CPP_BUILD_FAIL -- cluster cpp-compile-other
! Root cause (triage): ‘f2c_i4 jj_()’ redeclared as different kind of entity
! ------------------------------------------------------------------------

! { dg-do compile }
! { dg-options "-std=f2008" }
!
! PR fortran/48858
!
subroutine test
  integer :: l, m
  common /g/ l
  common /jj/ m
  bind(C,name="bar") :: /g/
  bind(C,name="foo") :: /jj/
end

subroutine g
  call jj()
end


