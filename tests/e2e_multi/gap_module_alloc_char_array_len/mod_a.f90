! gap_module_alloc_char_array_len — external (unconverted) module declaring an
! ALLOCATABLE CHARACTER array (CHARACTER(1), ALLOCATABLE :: CROW(:)).
! Stays native Fortran in the mixed build, mirroring STF_TEMPLATE_ARRAYS.f90
! in the MYSTRAN edd loop.
!
! Source: benchmarks/MYSTRAN/Source/Modules/STF_TEMPLATE_ARRAYS.f90
!   CHARACTER( 1*BYTE), ALLOCATABLE :: CROW(:)
!
! Prod cycle: ALLOCATE_TEMPLATE  Failure: BUILD_FAIL
!   ALLOCATE_TEMPLATE.cpp:77: error: no matching function for call to
!     'len(f2c::fortran_array<f2c::fstring<1>, 1>&)'
module mod_a
  implicit none
  character(1), allocatable :: crow(:)
end module mod_a
