! gap_mixed_class_vptr_dispatch_variant — converted C++ consumer.

subroutine run_variant(poly_val, poly_extra, poly_bonus, poly_resets, &
                       is_gc, is_child, gc_val, gc_bonus, ch_val, ch_extra)
    use native_hier_mod, only: base_t, child_t, grandchild_t, dispatch_poly
    use conv_helper_mod, only: check_cpp_poly
    implicit none
    integer, intent(out) :: poly_val, poly_extra, poly_bonus, poly_resets
    logical, intent(out) :: is_gc, is_child
    integer, intent(out) :: gc_val, gc_bonus, ch_val, ch_extra

    class(base_t), allocatable :: p
    type(grandchild_t) :: gc
    type(child_t) :: ch

    allocate(grandchild_t :: p)
    call dispatch_poly(p, 5)
    call check_cpp_poly(p, is_gc, is_child)
    select type (p)
    type is (grandchild_t)
        poly_val = p%val
        poly_extra = p%extra
        poly_bonus = p%bonus
        poly_resets = p%resets
    class default
        poly_val = -1
        poly_extra = -1
        poly_bonus = -1
        poly_resets = -1
    end select

    call dispatch_poly(gc, 4)
    gc_val = gc%val
    gc_bonus = gc%bonus

    call dispatch_poly(ch, 3)
    ch_val = ch%val
    ch_extra = ch%extra
end subroutine run_variant
