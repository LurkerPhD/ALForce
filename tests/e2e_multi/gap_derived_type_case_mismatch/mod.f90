! gap_derived_type_case_mismatch — native module that USEs the derived type
! from types_mod and declares a module variable of that type, mirroring
! CC_OUTPUT_DESCRIBERS:
!   USE DERIVED_DATA_TYPES, ONLY : OUTPUT_TARGETS
!   TYPE(OUTPUT_TARGETS) :: STRN_OUT = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
module desc_mod
  use types_mod, only: OUTPUT_TARGETS
  implicit none
  type(OUTPUT_TARGETS) :: STRN_OUT = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
end module desc_mod
