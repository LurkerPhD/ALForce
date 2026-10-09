! gap_generic_binding_absent_module_type_splitdim_variant — Fortran entry point
! (never converted).

program sdm_driver
    implicit none

    real(8) :: total
    logical :: ok

    call sdm_use(total, ok)

    write(*, '(A,F0.1)') 'total = ', total
    if (ok) then
        write(*, '(A)') 'sdm PASS'
    else
        write(*, '(A)') 'sdm FAIL'
        stop 1
    end if

end program sdm_driver
