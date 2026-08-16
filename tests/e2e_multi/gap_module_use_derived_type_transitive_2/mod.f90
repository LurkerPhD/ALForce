! gap_module_use_derived_type_transitive_2 — internal module that USEs the
! derived type from types_mod and declares a module variable WITH a
! structure-constructor initializer, mirroring CC_OUTPUT_DESCRIBERS:
!   USE DERIVED_DATA_TYPES, ONLY : OUTPUT_TARGETS
!   TYPE(OUTPUT_TARGETS) :: STRE_OUT = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
!
! Source: benchmarks/MYSTRAN/Source/Modules/CC_OUTPUT_DESCRIBERS.f90
!   TYPE(OUTPUT_TARGETS)              :: STRE_OUT  = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
!
! The initializer distinguishes this case from
! gap_module_use_derived_type_transitive (whose forc_out has no initializer):
! CC_STRE's STRE_OUT is default-constructed via a structure constructor.
module desc_mod
  use types_mod, only: output_targets
  implicit none
  type(output_targets) :: stre_out = output_targets(.true., .true., .false.)
end module desc_mod
