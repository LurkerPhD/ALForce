! gap_module_use_derived_type_transitive_variant — internal module that USEs the
! derived type from types_mod and declares a module variable of that type,
! mirroring CC_OUTPUT_DESCRIBERS:
!   USE DERIVED_DATA_TYPES, ONLY : OUTPUT_TARGETS
!   TYPE(OUTPUT_TARGETS) :: FORC_OUT = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
module desc_mod
  use types_mod, only: output_targets
  implicit none
  type(output_targets) :: forc_out
end module desc_mod
