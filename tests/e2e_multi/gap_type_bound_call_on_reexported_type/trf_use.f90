! gap_type_bound_call_on_reexported_type — the CONVERTED unit.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_19.F90
!   (every `call json%matrix_info(...)` / `json%deserialize(...)` /
!    `json%get(...)` in unit TEST_19 is a type-bound call on `json_core`, and
!    `json_core` is reached only through the json_module facade).
!
! Only this file is converted to C++.  Both modules are left Fortran: the
! facade because a producer is converted only after all its consumers PASS,
! and the declaring module because the facade itself is still Fortran.
!
! Root cause: `ExprTypeResolutionPass` learns a USE'd name from the module
! named on the USE line (`trf_facade`).  That module does not DECLARE `box_t`
! — it re-exports it — and an absent module contributes nothing to the scoped
! symbol table, so the declaration never enters the conversion's symbol scope
! and the type of `b` stays unknown; the type-bound reference `b%put(...)`
! therefore keeps cpp_type=None => error[H008] (HirMemberAccess), the
! pre-lowering HIR gate rejects the unit, and no .cpp is produced.
!
! Discriminating axis (measured with scripts_v2/run_pipeline.py; the module
! is on the include path in every row, so visibility is never the variable):
!   use trf_facade, only: box_t  + call b%put(...)       -> H008, no .cpp
!   use trf_decl,   only: box_t  + call b%put(...)       -> 0 errors, .cpp
!   use trf_facade, only: box_t  + call b%put_real(...)  -> H008, no .cpp
!   use trf_facade, only: box_t  + o%value = 2.5         -> 0 errors, .cpp
!   trf_use.f90 + include/trf_decl.f90 converted together -> 0 errors, .cpp
! The second row localises it to the FACADE (the direct declarer works); the
! third drops the generic-binding axis of gap_generic_binding_absent_module_type;
! the fourth drops the type-bound axis entirely.  The producer closure on the
! last row is illegal to commit as a test (see f2c_convert.txt), which is why
! it is measured here rather than encoded.

subroutine trf_use(value, ok)
    use trf_facade, only: box_t
    implicit none

    real, intent(out)    :: value
    logical, intent(out) :: ok

    type(box_t) :: b

    call b%put(2.5)                    ! type-bound (generic) call via the facade
    value = b%get_value()              ! type-bound function call via the facade
    ok = (abs(value - 2.5) < 1.0e-6)

end subroutine trf_use
