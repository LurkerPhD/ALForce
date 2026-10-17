! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / parameter_array_init_5.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: invalid cast from type ‘const f2c::arr<f2c::fstring<3>,
! 1>’ to type ‘int’
! ------------------------------------------------------------------------

! { dg-do run }
!
! PR fortran/41515
! Contributed by ros@rzg.mpg.de.
!
! Before, the "parm' string array was never initialized.
!
Module BUG3
contains
    Subroutine SR
    character(3)   :: parm(5)
    character(20)  :: str
    parameter(parm=(/'xo ','yo ','ag ','xr ','yr '/))

    str =    'XXXXXXXXXXXXXXXXXXXX'
    if(str /='XXXXXXXXXXXXXXXXXXXX') STOP 1
    write(str,*) parm
    if(str /= ' xo yo ag xr yr') STOP 2
    end subroutine SR
end Module BUG3
!
program TEST
    use bug3
    call sr
end program TEST
