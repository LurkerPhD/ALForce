! gap_type_bound_call_on_reexported_type_variant — Fortran entry point (never
! converted), plus the TOP-LEVEL external ``vrt_pad`` whose marker differs
! from the declaring module's namesake.

program vrt_driver
    implicit none

    real    :: value
    logical :: ok

    call vrt_use(value, ok)

    write(*, '(A,F0.4)') 'value = ', value
    if (ok) then
        write(*, '(A)') 'vrt PASS'
    else
        write(*, '(A)') 'vrt FAIL'
        stop 1
    end if

end program vrt_driver

subroutine vrt_pad(v)
    real, intent(in) :: v
    write(*, '(A,F0.2)') 'driver pad ', v
end subroutine vrt_pad
