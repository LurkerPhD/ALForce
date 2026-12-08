program gap_mixed_intent_out_allocatable_variant
    implicit none
    integer :: ok_eval, ok_ptr, ok_opt_pres, ok_opt_abs, ok_dyn, ok_ext, ok_rt

    call run_consumer(ok_eval, ok_ptr, ok_opt_pres, ok_opt_abs, ok_dyn, ok_ext, ok_rt)

    write(*, '(A,7(1X,I0))') 'RESULTS:', ok_eval, ok_ptr, ok_opt_pres, ok_opt_abs, ok_dyn, ok_ext, ok_rt
    if (ok_eval == 1 .and. ok_ptr == 1 .and. ok_opt_pres == 1 .and. &
        ok_opt_abs == 1 .and. ok_dyn == 1 .and. ok_ext == 1 .and. ok_rt == 1) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_intent_out_allocatable_variant
