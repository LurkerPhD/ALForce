! gap_type_bound_call_on_reexported_type_variant — the CONVERTED unit.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_19.F90
!   (type-bound calls on a type reached only through the json_module facade).
!
! The consumer names the FACADE and nothing else.  It gets ``box_t`` (with its
! bindings ``put`` / ``get_value``) through it, and it calls the TOP-LEVEL
! external ``vrt_pad`` — a name the declaring module also exports but the
! facade does not re-export, so nothing about the USE chain may travel with
! it.  A conversion that lifts the whole export set of ``vrt_decl`` into the
! facade (instead of propagating what the TYPE binds) mangles this call to
! the module's namesake and prints the module's marker.
!
! NOTE: no ``external vrt_pad`` declaration here on purpose — the point is
! that the callee is an ordinary implicit-interface external.

subroutine vrt_use(value, ok)
    use vrt_facade, only: box_t
    implicit none

    real, intent(out)    :: value
    logical, intent(out) :: ok

    type(box_t) :: b

    call b%put(2.5)                    ! type-bound (generic) call via the facade
    value = b%get_value()              ! type-bound function call via the facade
    call vrt_pad(value)                ! TOP-LEVEL external, not vrt_decl's
    ok = (abs(value - 2.5) < 1.0e-6)

end subroutine vrt_use
