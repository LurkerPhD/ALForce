program gap_mixed_deferred_char_result_variant
    implicit none
    interface
        function cpp_format_tag(tag, code) result(msg)
            character(len=*), intent(in) :: tag
            integer, intent(in) :: code
            character(len=:), allocatable :: msg
        end function cpp_format_tag
    end interface
    integer :: ok_mod, ok_zero, ok_tbp, ok_iface, ok_pptr
    integer :: ok_rev_pos, ok_rev_neg, ok_rev_empty
    character(len=:), allocatable :: s

    call run_consumer(ok_mod, ok_zero, ok_tbp, ok_iface, ok_pptr)

    s = 'seed'
    s = cpp_format_tag('beta', 5)
    if (allocated(s) .and. s == 'POS:beta:OK' .and. len(s) == 11) then
        ok_rev_pos = 1
    else
        ok_rev_pos = 0
    end if

    s = cpp_format_tag('err', -1)
    if (allocated(s) .and. s == 'NEG:err' .and. len(s) == 7) then
        ok_rev_neg = 1
    else
        ok_rev_neg = 0
    end if

    s = cpp_format_tag('zero', 0)
    if (allocated(s) .and. len(s) == 0) then
        ok_rev_empty = 1
    else
        ok_rev_empty = 0
    end if

    write(*, '(A,8(1X,I0))') 'RESULTS:', ok_mod, ok_zero, ok_tbp, ok_iface, ok_pptr, &
        ok_rev_pos, ok_rev_neg, ok_rev_empty
    if (ok_mod == 1 .and. ok_zero == 1 .and. ok_tbp == 1 .and. ok_iface == 1 .and. &
        ok_pptr == 1 .and. ok_rev_pos == 1 .and. ok_rev_neg == 1 .and. ok_rev_empty == 1) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program gap_mixed_deferred_char_result_variant
