! gap_type_bound_call_on_reexported_type — Fortran entry point (never converted).
! Keeps the Fortran side a runnable, self-checking test so criterion 1
! (all suite configs compile + run + exit 0) is met.

program trf_driver
    implicit none

    real    :: value
    logical :: ok

    call trf_use(value, ok)

    write(*, '(A,F0.4)') 'value = ', value
    if (ok) then
        write(*, '(A)') 'trf PASS'
    else
        write(*, '(A)') 'trf FAIL'
        stop 1
    end if

end program trf_driver
