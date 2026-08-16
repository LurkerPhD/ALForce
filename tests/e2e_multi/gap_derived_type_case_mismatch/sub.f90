! gap_derived_type_case_mismatch — converted unit that imports a derived-type
! module variable whose type is defined in a native module, mirroring CC_STRN:
!   USE CC_OUTPUT_DESCRIBERS, ONLY : STRN_OUT
!   STRN_OUT%WRITE_F06 = .FALSE.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_STRN.f90
!   USE CC_OUTPUT_DESCRIBERS, ONLY  :  STRN_OUT
!
! Prod cycle: L1A-CC/CC_STRN  Failure: BUILD_FAIL
!   CC_STRN.h: error: 'OUTPUT_TARGETS' does not name a type
!     extern OUTPUT_TARGETS F2C_ABI_MODULE(cc_output_describers, strn_out);
!
! Root cause: `_map_type` (src/type_mapping.py) maps `TYPE(name)` to a
! CppNamedType that preserves the Fortran source's case verbatim, while the
! re-emitted struct definition lower-cases the type name
! (`ModuleUsePass._ast_struct_def_to_cpp` does `name.lower()`).  For an
! EXTERNAL (native) module the variable's C++ type comes from
! `fortran_to_cpp_type` directly (no HIR/type_decl_pass case-folding), so the
! `extern OUTPUT_TARGETS ...` declaration references a spelling that no
! `struct` defines → C++ compile error.  Converted modules are unaffected
! because `type_decl_pass` lower-cases the derived-type name.
subroutine cc_strn
  use desc_mod, only: STRN_OUT
  implicit none
  STRN_OUT%WRITE_F06 = .FALSE.
end subroutine cc_strn
