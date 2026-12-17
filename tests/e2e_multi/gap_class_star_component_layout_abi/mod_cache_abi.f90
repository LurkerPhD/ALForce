! gap_class_star_component_layout_abi — native module declaring a derived type
! whose first component is `class(*), allocatable :: raw`, followed by an
! ordinary ALLOCATABLE array component.
!
! Source: benchmarks/027-dftd4/dftd4/build/_deps/multicharge-src/src/
!         multicharge/cache.f90 (cache_container) + test/unit/test_hessian.f90
! Prod cycle: build/_deps/multicharge-src/test/unit/test_hessian.f90 (CRASHED)
!
! gfortran lays out an ALLOCATABLE CLASS(*) descriptor as 24 bytes
! ({data, vptr, len}); alforce's f2c::poly is 32 bytes ({data, type, len,
! owns}).  Every component after `raw` therefore sits 8 bytes later in the
! generated C++ struct than in the native record (qvec at offset 32 in C++
! vs 24 in gfortran).  When a CONVERTED unit constructs the type locally and
! passes it to this NATIVE subroutine, the native side reads the C++
! poly's `owns = true` byte (offset 24) as qvec.data and calls
! deallocate/free on a bogus pointer.
module mod_cache_abi
    implicit none
    private
    public :: cache_container, reset_cache

    type :: cache_container
        class(*), allocatable :: raw
        real(8), allocatable :: qvec(:)
    end type cache_container

contains

    subroutine reset_cache(c)
        type(cache_container), intent(inout) :: c
        if (allocated(c%qvec)) deallocate(c%qvec)
        allocate(c%qvec(3))
        c%qvec = [1.0d0, 2.0d0, 3.0d0]
    end subroutine reset_cache

end module mod_cache_abi
