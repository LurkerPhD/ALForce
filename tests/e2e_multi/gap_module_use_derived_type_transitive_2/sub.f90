! gap_module_use_derived_type_transitive_2 — converted unit that imports a
! derived-type module variable whose type is defined in a TRANSITIVE
! (third) module, mirroring CC_STRE:
!   USE CC_OUTPUT_DESCRIBERS, ONLY : STRE_OUT
!   CALL COMPUTE_OUTPUT_TARGETS(STRE_OUT)
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_STRE.f90
!   USE CC_OUTPUT_DESCRIBERS, ONLY : STRE_OUT
!   (STRE_OUT is TYPE(OUTPUT_TARGETS); OUTPUT_TARGETS is defined in
!    DERIVED_DATA_TYPES and re-exported by CC_OUTPUT_DESCRIBERS via USE.)
! Prod cycle: L1A-CC/CC_STRE  Failure: BUILD_FAIL
!   CC_STRE.h:16:8: error: 'output_targets' does not name a type
!     extern output_targets F2C_ABI_MODULE(cc_output_describers, stre_out);
!
! Root cause: a USE-imported module variable whose type is a user-defined
! derived type is emitted as `extern output_targets F2C_ABI_MODULE(...)` in
! the using unit's .h, but the derived type's `struct` definition is only
! emitted in the DEFINING module's own header (types.h).  When the type is
! defined in a TRANSITIVE module (desc_mod USEs types_mod) AND both modules
! are converted in the same pipeline run (internal, different file_ids),
! the using unit's .h neither includes the defining header nor re-emits the
! struct, so the bare type name is undeclared → C++ compile error.
! (TypeDeclPass buckets structs by file_id; lowering only takes the current
!  file's bucket, so a struct defined in another converted file is dropped.)
subroutine cc_stre
  use desc_mod, only: stre_out
  implicit none
  stre_out%write_f06 = .false.
end subroutine cc_stre
