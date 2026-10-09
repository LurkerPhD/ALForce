! gap_absent_module_derived_type_member — Fortran entry point (never converted)
! Keeps the Fortran side a runnable, self-checking test so criterion 1
! (all 4 suite configs compile + run + exit 0) is met.

program dtm_driver
    use dtm_mod, only: dp
    implicit none

    integer  :: amount
    real(dp) :: weight
    logical  :: ok

    call dtm_use(amount, weight, ok)

    write(*, '(A,I0)') 'amount = ', amount
    write(*, '(A,F0.4)') 'weight = ', weight
    if (ok) then
        write(*, '(A)') 'dtm PASS'
    else
        write(*, '(A)') 'dtm FAIL'
        stop 1
    end if

end program dtm_driver
