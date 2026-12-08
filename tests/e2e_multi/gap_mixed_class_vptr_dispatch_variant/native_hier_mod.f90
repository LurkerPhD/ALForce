! gap_mixed_class_vptr_dispatch_variant — native (unconverted) Fortran 3-level hierarchy.
! Discriminating variant: tests dynamic-type vptr/vtable dispatch across
! a 3-level hierarchy (base_t -> child_t -> grandchild_t) where a polymorphic
! class(base_t) actual allocated as grandchild_t (or concrete grandchild_t /
! child_t passed to class(base_t)) crosses from converted C++ into native
! Fortran AND also returns to converted C++ for SELECT TYPE / SAME_TYPE_AS.

module native_hier_mod
    implicit none
    private
    public :: base_t, child_t, grandchild_t, dispatch_poly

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
        procedure, public :: step => child_step
        procedure, public :: run => child_run
    end type child_t

    type, extends(child_t) :: grandchild_t
        integer :: bonus = 0
    contains
        procedure, public :: step => grandchild_step
    end type grandchild_t

contains

    subroutine reset_base(me)
        class(base_t), intent(inout) :: me
        me%val = 0
        me%resets = me%resets + 1
    end subroutine reset_base

    subroutine child_reset(me)
        class(child_t), intent(inout) :: me
        call me%reset_base()
        me%extra = 1
    end subroutine child_reset

    subroutine child_step(me, delta)
        class(child_t), intent(inout) :: me
        integer, intent(in) :: delta
        me%val = me%val + delta
        me%extra = me%extra + delta * 2
    end subroutine child_step

    subroutine child_run(me, delta)
        class(child_t), intent(inout) :: me
        integer, intent(in) :: delta
        call me%step(delta)
    end subroutine child_run

    subroutine grandchild_step(me, delta)
        class(grandchild_t), intent(inout) :: me
        integer, intent(in) :: delta
        me%val = me%val + delta * 3
        me%extra = me%extra + delta * 4
        me%bonus = me%bonus + delta * 5
    end subroutine grandchild_step

    subroutine dispatch_poly(p, delta)
        class(base_t), intent(inout) :: p
        integer, intent(in) :: delta
        call p%reset()
        select type (p)
        type is (grandchild_t)
            p%bonus = 10
            call p%run(delta)
        type is (child_t)
            call p%run(delta)
        end select
    end subroutine dispatch_poly

end module native_hier_mod
