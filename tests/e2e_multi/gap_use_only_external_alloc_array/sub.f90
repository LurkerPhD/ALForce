! gap_use_only_external_alloc_array — USE ... ONLY imports an ALLOCATABLE
! array from an external (unconverted) module and reads it through a scalar
! subscript.  deepf2c emits the subscript as an ABI-mangled function call
! ``F2C_ABI_PROC(edat)(...)`` instead of an array reference, so the generated
! C++ fails to compile.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG1/ELMDAT1.f90
!   USE MODEL_STUF, ONLY : ..., EDAT, EPNT, ETYPE, RGRID, BGRID, VVEC, XEB, ...
!   EID  = EDAT(EPNTK)
!   EPNTK = EPNT(INT_ELEM_ID)
!   TYPE  = ETYPE(INT_ELEM_ID)
! Prod cycle: EMG/ELMDAT1  Failure: BUILD_FAIL
!   ELMDAT1.cpp: error: 'edat_' was not declared in this scope
!   ELMDAT1.cpp: error: 'epnt_' was not declared in this scope
!   ELMDAT1.cpp: error: 'etype_' was not declared in this scope
!   ... (every USE-imported external ALLOCATABLE array subscript)
!
! Root cause: the parser models ``name(expr)`` with a single scalar subscript
! as a FunctionCall, and ast_to_hir._precollect_array_decls only records
! arrays declared in THIS unit (Declaration/Dimension/PointerStmt nodes) —
! USE-imported arrays from an external module never enter _known_arrays, so
! _convert_call_expr keeps the FunctionCall.  Lowering (_lower_function_call)
! only unwraps "array as call" when ctx.global_symbols has an is_array symbol,
! but external-module variables are never collected into global_symbols, so it
! falls through to _lower_user_call → CppF2CAbiCall(name="edat") →
! F2C_ABI_PROC(edat)(...).  Scalar external-module variables take a different
! path (_lower_variable) and ARE mangled correctly, which is why TYPE/EID/ELGP
! compile while EDAT/EPNT/ETYPE do not.
subroutine get_elem(n, v)
  use gap_ext_alloc_mod, only: edat
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: v
  v = edat(n)
end subroutine get_elem
