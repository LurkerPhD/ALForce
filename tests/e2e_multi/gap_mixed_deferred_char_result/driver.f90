! gap_mixed_deferred_char_result — Fortran driver (never converted).
! Verifies mixed C++ -> native Fortran CHARACTER(LEN=:), ALLOCATABLE function result ABI.

program gap_mixed_deferred_char_result
    implicit none
    integer :: ok_expr, ok_concat, ok_loop, ok_tbp_absent, ok_tbp_present
    logical :: ok

    call run_consumer(ok_expr, ok_concat, ok_loop, ok_tbp_absent, ok_tbp_present)

    write(*, '(A,5(1X,I0))') 'RESULTS:', ok_expr, ok_concat, ok_loop, ok_tbp_absent, ok_tbp_present
    ok = (ok_expr == 1) .and. (ok_concat == 1) .and. (ok_loop == 1) .and. &
         (ok_tbp_absent == 1) .and. (ok_tbp_present == 1)
    if (ok) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_deferred_char_result
