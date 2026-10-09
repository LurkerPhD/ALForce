! gap_type_bound_call_on_reexported_type — the FACADE module (not converted).
!
! Source: benchmarks/016-json-fortran/json-fortran/src/json_module.F90
!   line 71: `use json_value_module` (without `only:`) re-exports `json_core`,
!   so a consumer that says `use json_module` obtains the type from THIS
!   module — while the type's declaration lives in json_value_module.F90.
!
! Re-exporting the name with `public :: box_t` is what makes `box_t`
! resolvable through `use trf_facade, only: box_t`, exactly as the facade
! makes `json_core` resolvable through `use json_module`.

module trf_facade
    use trf_decl, only: box_t
    implicit none
    public :: box_t
end module trf_facade
