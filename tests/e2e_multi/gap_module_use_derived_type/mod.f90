! gap_module_use_derived_type — external (unconverted) module defining a
! derived-type (user-defined TYPE) variable, imported by the converted
! subroutine via `USE <mod>, ONLY: <var>`.
!
! The module stays native Fortran in the mixed build, mirroring
! CC_OUTPUT_DESCRIBERS in the MYSTRAN pipeline (it is never converted).
!
! Source: benchmarks/MYSTRAN/Source/Modules/CC_OUTPUT_DESCRIBERS.f90
!   MODULE CC_OUTPUT_DESCRIBERS
!   USE DERIVED_DATA_TYPES, ONLY : OUTPUT_TARGETS
!   TYPE(OUTPUT_TARGETS) :: SPCF_OUT = OUTPUT_TARGETS(.TRUE., .TRUE., .FALSE.)
! Using unit: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_SPCF.f90
!   USE CC_OUTPUT_DESCRIBERS, ONLY : SPCF_OUT
!   CALL COMPUTE_OUTPUT_TARGETS(SPCF_OUT)
! Prod cycle: L1A-CC/CC_SPCF  Failure: BUILD_FAIL
!   CC_SPCF.h:17:8: error: 'output_targets' does not name a type
!     extern output_targets F2C_ABI_MODULE(cc_output_describers, spcf_out);
!
! Root cause: a USE-imported variable whose type is a user-defined derived
! type is emitted as `extern <typename> F2C_ABI_MODULE(mod, var)` in the using
! unit's .h header, but the derived type's `struct` definition is only emitted
! in the DEFINING module's own header.  The using unit's .h never includes the
! defining module's header (nor re-emits the struct), so the bare type name is
! undeclared → C++ compile error.  A PARAMETER or intrinsic-typed module
! variable works fine (its type name is a builtin, e.g. f2c_i4); only
! user-defined derived types break.
module output_targets_mod
  implicit none
  type :: output_targets
    logical :: write_f06
    logical :: write_op2
    logical :: write_pch
  end type output_targets
  type(output_targets) :: spcf_out
end module output_targets_mod
