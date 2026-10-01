! gap_derived_type_use_imported_kind_variant — discriminating variant of
! gap_derived_type_use_imported_kind.  The base gap test keeps the
! derived-type module native, so its struct body comes from the
! ModuleUsePass external-module snapshot.  Here BOTH modules are converted
! in the same file, so the struct body is mapped by TypeDeclPass from HIR
! — the KindResolutionPass path.  A fix that only patches the
! external-module snapshot (a proxy) leaves this CHECK failing.
!
! A stdout diff cannot distinguish the two paths: a wrongly-typed member
! (f2c_real instead of f2c_r8) only changes the value by float precision
! (~1e-7 relative), far below the diff runner's atol=0.5 / rtol=5% OR
! threshold, and a fully-converted program is internally layout-consistent.
! The generated struct member type is therefore the only observable — hence
! the structural CHECK assertion below.
!
! CODEGEN_CHECK — verified by CHECK assertions on the generated header:
!   C CHECK: HAS f2c_r8 x
!     (a REAL(DOUBLE) member must be 8-byte; the explanation is a
!      separate comment because the assertion pattern is the WHOLE rest of
!      the line — text appended to it becomes part of the pattern)
MODULE V_KIND_MOD
  INTEGER, PARAMETER :: DOUBLE = 8
END MODULE V_KIND_MOD

MODULE V_DERIVED_MOD
  USE V_KIND_MOD, ONLY : DOUBLE
  TYPE :: V_T
    INTEGER :: I
    INTEGER :: J
    REAL(DOUBLE) :: X
  END TYPE
END MODULE V_DERIVED_MOD
