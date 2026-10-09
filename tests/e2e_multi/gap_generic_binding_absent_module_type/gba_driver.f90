! gap_generic_binding_absent_module_type — Fortran entry point (never converted).
! Keeps the Fortran side a runnable, self-checking test so criterion 1
! (all suite configs compile + run + exit 0) is met.

program gba_driver
    use gba_mod, only: dp
    implicit none

    real(dp) :: value
    logical  :: ok

    call gba_use(value, ok)

    write(*, '(A,F0.4)') 'value = ', value
    if (ok) then
        write(*, '(A)') 'gba PASS'
    else
        write(*, '(A)') 'gba FAIL'
        stop 1
    end if

end program gba_driver
