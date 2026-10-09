! gap_type_bound_call_on_reexported_type_variant — the FACADE module
! (not converted).
!
! Re-exports ONLY the type (``use vrt_decl, only: box_t`` + ``public ::
! box_t``), so ``vrt_pad`` stays out of the facade's export set — the same
! shape as json-fortran's ``use json_value_module`` in json_module.F90
! re-exporting ``json_core``.

module vrt_facade
    use vrt_decl, only: box_t
    implicit none
    public :: box_t
end module vrt_facade
