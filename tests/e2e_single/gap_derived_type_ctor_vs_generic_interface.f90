! gap_derived_type_ctor_vs_generic_interface.f90 — a reference that is a
! DERIVED-TYPE CONSTRUCTOR is routed to generic-interface resolution when a
! generic interface of the SAME NAME is visible, so the generic name survives
! unresolved and the H008 gate rejects the unit (no .cpp produced).
!
! Source pattern: benchmark/016-json-fortran/json-fortran/test/jf_test_34.F90
!   json = json_core( escape_solidus = .true.,&
!                     stop_on_error = .true.)
! where `json_core` is BOTH a visible derived type (json_value_module.F90:158
!   type,public :: json_core)
! and a generic interface of the same name (json_value_module.F90:965)
!   interface json_core
!      module procedure initialize_json_core
!   end interface
!
! Prod cycle: 016-json-fortran, stem test/jf_test_34.F90
!        Failure: HIR gate: unit 'TEST_34' contains an untyped expression
!        (HirFunctionCall): ExprTypeResolutionPass left cpp_type=None
! Fortran: PASS (compiles & runs; prints the self-check line)
! alforce: FAIL (H008 — generator error, no .cpp produced)
!
! Root cause (measured on the corpus file, then reduced to this case):
!   ExprTypeResolutionPass._call_type answers a derived-type constructor from
!   `_is_struct_name(expr.name)` — the pass's struct authority (`ctx.struct_defs`
!   for converted modules, `ctx.external_struct_defs` for native ones).  But it
!   reaches its GENERIC-INTERFACE branch FIRST (the FLAT, visibility-blind
!   `ctx.interface_map`), and that branch refuses to answer whenever the name
!   appears there with a DIFFERENT specific:
!       declares_other_procedures = any(p.lower() != expr.name.lower() ...)
!       if declares_other_procedures: return None
!   A constructor reference therefore comes back untyped, the H008 gate
!   reports it, and no .cpp is produced.  Measured on this case, the
!   reference still carries the GENERIC spelling when the gate runs, and
!   every fact the two authorities hold is identical to the corpus file's
!   (`json_core`), side by side:
!                      this case      corpus jf_test_34
!     _symbol_type           None            None
!     _symbol(name)          a symbol with used_as_function=True, no type
!     _is_struct_name        True            True
!     flat interface_map     ['make_t']      ['initialize_json_core']
!     callee_signatures      absent          absent
!   The two reductions reach the same refusing branch from different sides —
!   here GenericInterfaceResolve's per-unit, visibility-aware scope DOES offer
!   the specific and the keyword actual fails to bind it; on the corpus file
!   that scope offers no specific at all (the generic is not visible through
!   the USE chain, while the flat map still lists it) — which is why the fix
!   belongs at the constructor-vs-generic decision, not in generic matching.
!
! Controls (measured on copies of THIS file, each under: python3
! scripts_v2/run_pipeline.py --to-step transpile --fc gfortran <file>):
!   * POSITIONAL `v = t(7)`, interface kept                  -> CONVERTS
!   * keyword `v = t(flag=7)` when the specific's dummy is
!     itself named `flag`                                    -> CONVERTS
!   * the SAME file with the interface block deleted          -> CONVERTS
!   Only the combination below (interface visible AND the keyword actual does
!   not bind the specific) refuses.  So keyword association is not the defect
!   by itself, and neither is the derived type: it is the constructor-vs-generic
!   decision this file pins.

module gap_dtcvi_mod
  implicit none
  private
  public :: t

  type :: t
     integer :: flag = 0
  end type t

  ! The specific is deliberately NOT named `t`: `t` names the derived type,
  ! and this interface makes the constructor ambiguous unless the constructor
  ! wins.
  interface t
     module procedure make_t
  end interface

contains

  function make_t(x) result(r)
    integer, intent(in) :: x
    type(t) :: r
    r%flag = x
  end function make_t

end module gap_dtcvi_mod

program gap_derived_type_ctor_vs_generic_interface
  use gap_dtcvi_mod
  implicit none

  type(t) :: v

  v = t(flag = 7)

  print '(A,I0)', 't%flag = ', v%flag
  if (v%flag /= 7) then
    print '(A)', 'FAIL: derived-type constructor did not set the component'
    stop 1
  end if
  print '(A)', 'GAP_DERIVED_TYPE_CTOR_VS_GENERIC_INTERFACE OK'

end program gap_derived_type_ctor_vs_generic_interface
