! gap_mixed_class_vptr_dispatch_variant — converted C++ helper module.
! Verifies C++ SELECT TYPE, SAME_TYPE_AS, and EXTENDS_TYPE_OF on the same
! class(base_t) descriptor that crosses into native Fortran.

module conv_helper_mod
    use native_hier_mod, only: base_t, child_t, grandchild_t
    implicit none
    private
    public :: check_cpp_poly

contains

    subroutine check_cpp_poly(p, is_gc, is_child)
        class(base_t), intent(in) :: p
        logical, intent(out) :: is_gc
        logical, intent(out) :: is_child
        type(grandchild_t) :: mold_gc
        type(child_t) :: mold_ch

        is_gc = same_type_as(p, mold_gc) .and. extends_type_of(p, mold_ch)
        is_child = .false.
        select type (p)
        type is (grandchild_t)
            is_gc = is_gc .and. .true.
        class default
            is_gc = .false.
        end select
        select type (p)
        class is (child_t)
            is_child = .true.
        end select
    end subroutine check_cpp_poly

end module conv_helper_mod
