! gap_scalar_alloc_component_layout — native module declaring a derived type
! whose scalar ALLOCATABLE component (`weight`) is followed by a trailing
! REAL(8) component (`trailing`).
!
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/
!         multicharge/model/type.F90  (mchrg_model_type)
!         real(wp), allocatable :: kcnrad
!         class(ncoord_type), allocatable :: ncoord
! Prod cycle: build/_deps/multicharge-src/test/unit/test_pbc.f90
!   (CRASHED: multicharge-tester pbc -> SIGSEGV in mctc_ncoord_type::ncoord)
!
! gfortran lays out a scalar ALLOCATABLE component descriptor as 8 bytes
! (a single data pointer; measured DWARF: kcnrad at 384, ncoord at 392).
! alforce emits the component as `f2c::scalar_ptr<T>` = 16 bytes
! `{ T* ptr_; bool owned_; }`, so every component AFTER the scalar ALLOCATABLE
! component sits 8 bytes later in the generated C++ struct than in the native
! Fortran record.  In the mixed build a converted unit holding a native
! record therefore reads/writes the shifted fields at the wrong byte offsets.
module mod_scalar_alloc_layout
    implicit none
    private
    public :: holder_t, fill_holder

    type :: holder_t
        real(8), allocatable :: weight
        real(8) :: trailing
    end type holder_t

contains

    subroutine fill_holder(h)
        type(holder_t), intent(inout) :: h
        h%trailing = 7.0d0
    end subroutine fill_holder

end module mod_scalar_alloc_layout
