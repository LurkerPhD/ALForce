! gap_absent_module_class_descriptor — Fortran entry point (never converted).
! Keeps the Fortran side a runnable, self-checking test so criterion 1
! (all 4 suite configs compile + run + exit 0) is met.

program dtm_driver
    implicit none

    integer :: native_n
    integer :: conv_n
    logical :: ok

    call dtm_use(native_n, conv_n, ok)

    write(*, '(A,I0)') 'native_n = ', native_n
    write(*, '(A,I0)') 'conv_n = ', conv_n
    if (ok) then
        write(*, '(A)') 'cdv PASS'
    else
        write(*, '(A)') 'cdv FAIL'
        stop 1
    end if

end program dtm_driver
