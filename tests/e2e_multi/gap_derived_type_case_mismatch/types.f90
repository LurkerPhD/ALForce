! gap_derived_type_case_mismatch — a NATIVE (unconverted) module defines a
! derived type with an UPPER-CASE name, and a converted unit USEs a module
! variable of that type.  Fortran is case-insensitive, but the generated C++
! is not: the re-emitted `struct` uses the lower-cased name while the `extern`
! declaration keeps the Fortran source's original case, so the two no longer
! refer to the same C++ type.
!
! Source: benchmarks/MYSTRAN/Source/Modules/DERIVED_DATA_TYPES.f90
!   TYPE OUTPUT_TARGETS
!      LOGICAL :: WRITE_F06
!      LOGICAL :: WRITE_OP2
!      LOGICAL :: WRITE_PCH
!   END TYPE OUTPUT_TARGETS
!
! The UPPER-CASE type name is the trigger: with a lower-case name the two
! C++ spellings coincide and the mismatch is hidden (see
! gap_module_use_derived_type_transitive, whose `output_targets` is all
! lower-case and passes).
module types_mod
  implicit none
  type :: OUTPUT_TARGETS
    logical :: WRITE_F06
    logical :: WRITE_OP2
    logical :: WRITE_PCH
  end type OUTPUT_TARGETS
end module types_mod
