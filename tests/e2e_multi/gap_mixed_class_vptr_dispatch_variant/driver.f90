! gap_mixed_class_vptr_dispatch_variant — Fortran driver (never converted).

program gap_mixed_class_vptr_dispatch_variant
    implicit none
    integer :: poly_val, poly_extra, poly_bonus, poly_resets
    logical :: is_gc, is_child
    integer :: gc_val, gc_bonus, ch_val, ch_extra
    logical :: ok

    call run_variant(poly_val, poly_extra, poly_bonus, poly_resets, &
                     is_gc, is_child, gc_val, gc_bonus, ch_val, ch_extra)

    write(*, '(A,4(1X,I0),2(1X,L1),4(1X,I0))') 'RESULTS:', &
        poly_val, poly_extra, poly_bonus, poly_resets, &
        is_gc, is_child, gc_val, gc_bonus, ch_val, ch_extra

    ok = (poly_val == 15) .and. (poly_extra == 21) .and. &
         (poly_bonus == 35) .and. (poly_resets == 1) .and. &
         is_gc .and. is_child .and. &
         (gc_val == 12) .and. (gc_bonus == 30) .and. &
         (ch_val == 3) .and. (ch_extra == 7)
    if (ok) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_class_vptr_dispatch_variant
