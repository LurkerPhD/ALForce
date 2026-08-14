! gap_internal_module_param_undefined — a PARAMETER (compile-time) constant
! defined in a pure-data module that IS part of the converted input set
! (internal, like CONSTANTS_1 in the MYSTRAN pipeline, which run_pipeline.py
! receives but whose stem stays native Fortran in the mixed build).
!
! The module has no procedures, so its own .cpp lowers to an empty
! translation unit (early return in lowering) — the PARAMETER constant's
! file-scope definition is never emitted.
module gap_internal_param_mod
  implicit none
  real(8), parameter :: zero = 0.0d0
end module gap_internal_param_mod
