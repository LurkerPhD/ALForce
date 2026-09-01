! gap_derived_type_dummy_arg_use_imported — a subroutine whose DUMMY argument is
! a USE-imported user-defined derived type, mirroring COMPUTE_OUTPUT_TARGETS:
!   USE DERIVED_DATA_TYPES, ONLY : OUTPUT_TARGETS
!   TYPE(OUTPUT_TARGETS), INTENT(OUT) :: REQUEST_OUT
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/COMPUTE_OUTPUT_TARGETS.f90
! Prod cycle: L1A-CC/COMPUTE_OUTPUT_TARGETS  Failure: BUILD_FAIL
!   COMPUTE_OUTPUT_TARGETS.cpp:22:5: error: 'output_targets' was not declared in
!   this scope
!     output_targets& request_out = *static_cast<output_targets*>(_p_request_out);
!
! Root cause: a derived-type dummy argument is lowered to a void* parameter and
! cast back with the derived type name, but the `struct` definition lives only
! in the DEFINING module's own header (types.h).  The using unit's .cpp/.h
! neither includes that header nor re-emits the struct, so the bare type name is
! undeclared → C++ compile error.
!
! deepf2c:   FAIL (build: 'output_targets' does not name a type)
! Fortran:   PASS (prints F T)
module types_mod
  implicit none
  type :: output_targets
    logical :: write_f06
    logical :: write_op2
    logical :: write_pch
  end type output_targets
end module types_mod
