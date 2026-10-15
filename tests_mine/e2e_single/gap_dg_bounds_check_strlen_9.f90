! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / bounds_check_strlen_9.f90
! Red: CPP_BUILD_FAIL -- cluster array-constructor-or-operator
! Root cause (triage): array constructor / whole-array operator: no
! matching function for call to ‘f2c_arg(<brace-enclosed initializer
! list>)’
! ------------------------------------------------------------------------

! { dg-do run }
! { dg-options "-fbounds-check" }
!
! PR fortran/40452
! The following program is valid Fortran 90 and later.
! The storage-sequence association of the dummy argument
! allows that the actual argument ["ab", "cd"] is mapped
! to the dummy argument a(1) which perfectly fits.
! (The dummy needs to be an array, however.)
!

program test
  implicit none
  call sub(["ab", "cd"])
contains
  subroutine sub(a)
   character(len=4) :: a(1)
   print *, a(1)
  end subroutine sub
end program test
