! gap_empty_abstract_parent_cross_file_layout — the CONVERTED consumer.
!
! Constructs rational_param (whose empty parent is declared in another source
! file) and hands it to native Fortran read_param.
subroutine useparam(s6, s8, s9)
    use mod_param, only : rational_param, read_param
    implicit none
    real(8), intent(out) :: s6, s8, s9
    type(rational_param) :: p

    p = rational_param(s6=1.0d0, s8=0.5d0, s9=0.0d0, &
        & a1=0.25d0, a2=4.0d0, alp=16.0d0)
    call read_param(p, s6, s8, s9)
end subroutine useparam
