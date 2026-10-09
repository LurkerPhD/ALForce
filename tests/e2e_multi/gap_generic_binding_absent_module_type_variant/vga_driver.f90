! gap_generic_binding_absent_module_type_variant — Fortran entry point (never
! converted).  Keeps the Fortran side a runnable, self-checking test so
! criterion 1 (all suite configs compile + run + exit 0) is met.

program vga_driver
    implicit none

    real(8) :: sum
    integer :: last
    logical :: ok

    call vga_use(sum, last, ok)

    write(*, '(A,F0.1)') 'sum  = ', sum
    write(*, '(A,I0)')   'last = ', last
    if (ok) then
        write(*, '(A)') 'vga PASS'
    else
        write(*, '(A)') 'vga FAIL'
        stop 1
    end if

end program vga_driver
