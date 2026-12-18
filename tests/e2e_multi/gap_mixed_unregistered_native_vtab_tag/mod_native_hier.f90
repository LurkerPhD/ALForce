! gap_mixed_unregistered_native_vtab_tag — native module defining an abstract
! base type and two concrete extensions, plus a native factory that allocates
! an `a_t` into a `class(base_t), allocatable` dummy.
!
! Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/
!         multicharge/model/type.F90 (mchrg_model_type / eeq_model /
!         eeqbc_model) + param.f90 (new_eeq2019_model)
! Prod cycle: build/_deps/multicharge-src/test/unit/test_pbc.f90
!   (CRASHED: multicharge-tester pbc eeq-dadr-ice -> SIGABRT
!    "a polymorphic type tag is not an alforce token (unregistered native
!    compiler type_info in the descriptor)")
!
! The native gfortran side stores its own __vtab pointer in the descriptor's
! second word.  alforce's runtime resolves that only if the matching
! poly_tag_derived<T>() token was instantiated and registered in the process.
! When the converted unit's SELECT TYPE only names the OTHER concrete type
! (b_t) as a guard, a_t's vtab is never registered and the matcher aborts
! instead of selecting CLASS DEFAULT.
module mod_native_hier
    implicit none
    private
    public :: base_t, a_t, b_t, make_a

    type, abstract :: base_t
        integer :: id = 0
    end type base_t

    type, extends(base_t) :: a_t
        integer :: extra_a = 1
    end type a_t

    type, extends(base_t) :: b_t
        integer :: extra_b = 2
    end type b_t

contains

    subroutine make_a(p)
        class(base_t), allocatable, intent(out) :: p
        allocate(a_t :: p)
        p%id = 7
    end subroutine make_a

end module mod_native_hier
