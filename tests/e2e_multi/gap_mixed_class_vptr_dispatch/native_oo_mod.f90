! gap_mixed_class_vptr_dispatch — native (unconverted) Fortran module.
! Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_oo_module.f90
!         + test/bspline_parametric_curve_test.f90
! Prod cycle: test/bspline_parametric_curve_test (CRASHED: std::bad_alloc / SIGABRT)
!
! Root cause: converted C++ caller passes f2c::make_class_desc_tagged(obj) for a
! class(child_t) passed-object dummy, placing ALFORCE's f2c::poly_type* in _vptr
! instead of the native Fortran compiler's vtable pointer.  When the native
! Fortran procedure performs polymorphic type-bound dispatch on `me`
! (`call me%reset()` for a deferred parent TBP, or `call me%step(...)` for an
! overridable child TBP), the indirect call through `me->_vptr` jumps into an
! unrelated f2c::poly_type function pointer (e.g. f2c::poly_clone_array<T> at
! offset 0x40 on gfortran) and crashes with std::bad_alloc / SIGABRT or SIGSEGV.

module native_oo_mod
    implicit none
    private
    public :: base_t, child_t

    type, abstract :: base_t
        integer :: val = 0
        integer :: resets = 0
    contains
        procedure, non_overridable :: reset_base
        procedure(reset_iface), deferred, public :: reset
    end type base_t

    abstract interface
        subroutine reset_iface(me)
            import :: base_t
            implicit none
            class(base_t), intent(inout) :: me
        end subroutine reset_iface
    end interface

    type, extends(base_t) :: child_t
        integer :: extra = 0
    contains
        procedure, public :: reset => child_reset
        generic, public :: init => child_init
        procedure :: child_init
        procedure, public :: step => child_step
        procedure, public :: run => child_run
    end type child_t

contains

    subroutine reset_base(me)
        class(base_t), intent(inout) :: me
        me%val = 0
        me%resets = me%resets + 1
    end subroutine reset_base

    subroutine child_reset(me)
        class(child_t), intent(inout) :: me
        call me%reset_base()
        me%extra = 0
    end subroutine child_reset

    subroutine child_init(me, v)
        class(child_t), intent(inout) :: me
        integer, intent(in) :: v
        call me%reset()          ! polymorphic dispatch via me->_vptr (deferred TBP)
        me%val = v
        me%extra = v * 2
    end subroutine child_init

    subroutine child_step(me, delta)
        class(child_t), intent(inout) :: me
        integer, intent(in) :: delta
        me%val = me%val + delta
        me%extra = me%extra + delta
    end subroutine child_step

    subroutine child_run(me, delta)
        class(child_t), intent(inout) :: me
        integer, intent(in) :: delta
        call me%step(delta)      ! polymorphic dispatch via me->_vptr (overridable TBP)
    end subroutine child_run

end module native_oo_mod
