! gap_absent_module_derived_type_member_variant — Fortran entry point (never
! converted).  Prints whether the converted consumer agreed with the Fortran
! reference, so the case is a runnable, self-checking oracle.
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
