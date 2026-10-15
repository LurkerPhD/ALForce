! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr67496.f90
! Red: CPP_BUILD_FAIL -- cluster name-declaration-mismatch
! Root cause (triage): a name's declaration and its use disagree after
! mangling: ‘a’ was not declared in this scope
! ------------------------------------------------------------------------

! PR fortran/67496
! { dg-do compile }

  type :: a
  end type a
  type :: b
    type (a) :: j(1)
  end type b
  type(a) :: x
  type(b) :: y
  y = b((/x/))
end
