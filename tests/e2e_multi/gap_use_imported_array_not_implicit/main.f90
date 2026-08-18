program gap_main
  ! Driver: does NOT reference converted-module entities directly (the
  ! mixed build compiles this file with the native Fortran compiler, whose
  ! stub for the converted module has no members).  All module-entity access
  ! happens inside the converted C++ subprograms.
  call gap_sub
end program
