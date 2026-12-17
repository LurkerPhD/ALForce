! gap_scalar_alloc_component_layout — Fortran entry point (never converted).
program driver
    implicit none
    real(8) :: total
    call conv_use(total)
    write(*, '(A,ES24.16)') 'total=', total
    if (abs(total - 7.0d0) < 1.0d-12) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program driver
