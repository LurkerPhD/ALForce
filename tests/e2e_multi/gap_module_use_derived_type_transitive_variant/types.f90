! gap_module_use_derived_type_transitive_variant — defines the derived type
! `output_targets` that is transitively USEd by the converted unit.
!
! Source: benchmarks/MYSTRAN/Source/Modules/DERIVED_DATA_TYPES.f90
!   TYPE OUTPUT_TARGETS
!      LOGICAL :: WRITE_F06
!      LOGICAL :: WRITE_OP2
!      LOGICAL :: WRITE_PCH
!   END TYPE OUTPUT_TARGETS
module types_mod
  implicit none
  type :: output_targets
    logical :: write_f06
    logical :: write_op2
    logical :: write_pch
  end type output_targets
end module types_mod
