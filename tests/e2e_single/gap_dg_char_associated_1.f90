! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / char_associated_1.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘associated(f2c::ptr_array<f2c::fstring<5> >&, f2c::array<f2c:
! ------------------------------------------------------------------------

! Check that associated works correctly for character arrays.
! { dg-do run }
program main
  character (len = 5), dimension (:), pointer :: ptr
  character (len = 5), dimension (2), target :: a = (/ 'abcde', 'fghij' /)
  ptr => a
  if (.not. associated (ptr, a)) STOP 1
end program main
