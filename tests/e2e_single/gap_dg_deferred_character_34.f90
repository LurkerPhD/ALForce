! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / deferred_character_34.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no match for ‘operator=’ (operand types are
! ‘f2c::array<f2c::fstring_dyn, 1, f2c::abi>’ {aka ‘f
! ------------------------------------------------------------------------

! { dg-do run }
! PR fortran/90561
! This used to ICE.
! Original test case by Gerhard Steinmetz.
program p
   character(:), allocatable :: z(:)
   z = [character(2):: 'ab', 'xy']
   z = z(2)
   if (any(z /= 'xy')) stop 1
end
