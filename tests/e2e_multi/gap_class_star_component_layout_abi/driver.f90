! gap_class_star_component_layout_abi — Fortran entry point (never converted).
program driver
    implicit none
    real(8) :: total
    call conv_use(total)
    if (abs(total - 6.0d0) < 1.0d-12) then
        write(*, '(A,ES12.4,A)') 'total=', total, ' PASS'
    else
        write(*, '(A,ES12.4,A)') 'total=', total, ' FAIL'
        stop 1
    end if
end program driver
