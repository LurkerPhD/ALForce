! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / transfer_simplify_5.f90
! Red: CPP_BUILD_FAIL -- cluster polymorphism-and-pointers
! Root cause (triage): CLASS(*)/derived-type/pointer semantics: no
! matching function for call to
! ‘f2c::ptr_array<int>::ptr_array(<brace-enclosed initializer list>)’
! ------------------------------------------------------------------------

! { dg-do compile }
! Tests the fix for PR32689, in which the TRANSFER with MOLD
! an array variable, as below, did not simplify.
!
! Contributed by Harald Anlauf <anlauf@gmx.de>
!
program gfcbug67
  implicit none

  type mytype
     integer, pointer :: i(:) => NULL ()
  end type mytype
  type(mytype) :: t

  print *, size (transfer (1, t% i))
end program gfcbug67
