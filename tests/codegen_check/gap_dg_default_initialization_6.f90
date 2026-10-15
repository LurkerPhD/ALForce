! CODEGEN_CHECK
! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / default_initialization_6.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: expected
! unqualified-id before ‘.’ token
! ------------------------------------------------------------------------

! { dg-do compile }
!
! PR fortran/41600
!
  implicit none
  type t
     integer :: X = -999.0
  end type t
  class(t), allocatable :: y(:)
  allocate (t :: y(1))
end
