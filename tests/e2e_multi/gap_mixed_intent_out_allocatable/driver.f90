! gap_mixed_intent_out_allocatable — Fortran driver (never converted).
! Verifies mixed C++ -> native Fortran ALLOCATABLE, INTENT(OUT) deallocation.

program gap_mixed_intent_out_allocatable
    implicit none
    integer :: ok_pair, ok_mat, sz_plain, sum_plain, was_alloc_in, alloc_after
    logical :: ok

    call run_consumer(ok_pair, ok_mat, sz_plain, sum_plain, was_alloc_in, alloc_after)

    write(*, '(A,6(1X,I0))') 'RESULTS:', ok_pair, ok_mat, sz_plain, sum_plain, was_alloc_in, alloc_after
    ok = (ok_pair == 1) .and. (ok_mat == 1) .and. &
         (sz_plain == 3) .and. (sum_plain == 21) .and. &
         (was_alloc_in == 0) .and. (alloc_after == 0)
    if (ok) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_intent_out_allocatable
