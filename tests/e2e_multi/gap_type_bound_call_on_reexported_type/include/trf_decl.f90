! gap_type_bound_call_on_reexported_type — the DECLARING module (not converted).
!
! Source: benchmarks/016-json-fortran/json-fortran/src/json_value_module.F90
!   (declares `json_core` — `type,public :: json_core` at line 158 — whose
!    type-bound bindings `deserialize` / `get` / `matrix_info` / `print` ...
!    are what the failing stem calls).
!
! Reached by the converted unit only THROUGH the facade module
! `trf_facade.f90` (which re-exports `box_t` via `use trf_decl, only: box_t`),
! exactly as json-fortran's `json_module.F90:71` does with
! `use json_value_module` (no `only:`) for `json_core`.
!
! This file lives under include/ and is NOT listed in f2c_convert.txt, so it
! stays Fortran while remaining visible to `use` resolution — the mandatory
! intermediate state of the EDD layering (scripts_v2/edd/dependency.py::
! producer_ready), not an artefact.

module trf_decl
    implicit none
    private
    public :: box_t

    type :: box_t
        real :: value = 0.0
    contains
        procedure :: put_real
        generic, public :: put => put_real
        procedure :: get_value
    end type box_t

contains

    subroutine put_real(self, v)
        class(box_t), intent(inout) :: self
        real, intent(in) :: v
        self%value = v
    end subroutine put_real

    function get_value(self) result(v)
        class(box_t), intent(in) :: self
        real :: v
        v = self%value
    end function get_value

end module trf_decl
