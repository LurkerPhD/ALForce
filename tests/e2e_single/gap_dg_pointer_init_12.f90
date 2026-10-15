! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pointer_init_12.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator=’ (operand types are
! ‘f2c::scalar_ptr<f2c::fstring_dyn>’ and ‘f2c::fstri
! ------------------------------------------------------------------------

! { dg-do compile }
! PR 94347 - this used to cause an ICE.
! Original test case by "Serghei".
program main
    character(10), target :: a
    character(:), pointer :: p => null()
    p => a
end program main
