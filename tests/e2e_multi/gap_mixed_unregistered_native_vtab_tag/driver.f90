! gap_mixed_unregistered_native_vtab_tag — Fortran entry point (never converted).
program driver
    implicit none
    integer :: kind, value
    call conv_use(kind, value)
    write(*, '(A,1X,I0,1X,I0)') 'RESULT:', kind, value
    if (kind == 1 .and. value == 7) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program driver
