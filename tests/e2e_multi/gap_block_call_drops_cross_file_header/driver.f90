! gap_block_call_drops_cross_file_header — driver
!
! x = [1,2,3] → twice(x) = [2,4,6]; scale(x) = [3,6,9];
!               x + y = [5,10,15].
! Fortran: prints those values and PASS.
! alforce: consumer.cpp does not build ('__gap_mod_MOD_twice_rk' was not
!          declared in this scope).
program driver
    use consumer, only: consume
    implicit none
    real :: x(3)
    x = [1.0, 2.0, 3.0]
    call consume(3, x)
    print '(A,3F8.1)', 'x   =', x
    if (all(abs(x - [5.0, 10.0, 15.0]) < 1e-6)) then
        print '(A)', 'PASS'
    else
        print '(A)', 'FAIL'
    end if
end program driver
