! gap_mixed_class_vptr_dispatch — Fortran driver (never converted).
! Verifies values produced via mixed C++ -> native Fortran class(T) TBP calls.

program gap_mixed_class_vptr_dispatch
    implicit none
    integer :: mid_val, mid_extra, end_val, end_extra, resets
    logical :: ok

    call run_consumer(mid_val, mid_extra, end_val, end_extra, resets)

    write(*, '(A,5(1X,I0))') 'RESULTS:', mid_val, mid_extra, end_val, end_extra, resets
    ok = (mid_val == 15) .and. (mid_extra == 25) .and. &
         (end_val == 7)  .and. (end_extra == 14) .and. (resets == 2)
    if (ok) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_class_vptr_dispatch
