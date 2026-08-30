! gap_module_use_derived_type_transitive_variant — converted unit that imports a
! derived-type module variable whose type is defined in a TRANSITIVE
! (third) module, mirroring CC_ELFO:
!   USE CC_OUTPUT_DESCRIBERS, ONLY : FORC_OUT
!   CALL COMPUTE_OUTPUT_TARGETS(FORC_OUT)
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_ELFO.f90
!   USE CC_OUTPUT_DESCRIBERS, ONLY : FORC_OUT
!   (FORC_OUT is TYPE(OUTPUT_TARGETS); OUTPUT_TARGETS is defined in
!    DERIVED_DATA_TYPES and re-exported by CC_OUTPUT_DESCRIBERS via USE.)
! Prod cycle: L1A-CC/CC_ELFO  Failure: BUILD_FAIL
!   CC_ELFO.h:20:8: error: 'output_targets' does not name a type
!     extern output_targets F2C_ABI_MODULE(cc_output_describers, forc_out);
!
! Root cause: a USE-imported module variable whose type is a user-defined
! derived type is emitted as `extern output_targets F2C_ABI_MODULE(...)` in
! the using unit's .h, but the derived type's `struct` definition is only
! emitted in the DEFINING module's own header (types.h).  When the type is
! defined in a TRANSITIVE module (desc_mod USEs types_mod), the using unit's
! .h neither includes the defining header nor re-emits the struct, so the
! bare type name is undeclared → C++ compile error.
subroutine cc_elfo
  use desc_mod, only: forc_out
  implicit none
  forc_out%write_f06 = .false.
end subroutine cc_elfo
