! gap_empty_abstract_parent_layout — Fortran entry point (never converted).
! Self-checks the parameter fields read by native Fortran after useparam
! constructed them on the converted side.
program driver
    implicit none
    real(8) :: s6, s8, s9

    call useparam(s6, s8, s9)

    write(*, '(A,3(ES14.6,1X))') 'params=', s6, s8, s9
    if (abs(s6 - 1.0d0) < 1.0d-12 .and. &
        abs(s8 - 0.5d0) < 1.0d-12 .and. &
        abs(s9 - 0.0d0) < 1.0d-12) then
        write(*, '(A)') 'PASS'
    else
        write(*, '(A)') 'FAIL'
        stop 1
    end if
end program driver
