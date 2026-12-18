! gap_empty_abstract_parent_layout — the CONVERTED consumer.
!
! Constructs the extended parameter type (whose parent part is empty) and
! hands it to NATIVE Fortran read_param.  The generated C++ struct shifts
! every component by 8 bytes because the empty abstract parent is embedded
! as a 1-byte (padded) member, so the native callee reads s6 = 0, s8 = 1.0,
! s9 = 0.5 instead of s6 = 1.0, s8 = 0.5, s9 = 0.0.
!
! alforce:  FAIL (DIFF: params= 0.000000E+00 1.000000E+00 0.500000E+00)
! Fortran:  PASS (params= 1.000000E+00 5.000000E-01 0.000000E+00)
subroutine useparam(s6, s8, s9)
    use mod_damping, only : rational_param, read_param
    implicit none
    real(8), intent(out) :: s6, s8, s9
    type(rational_param) :: p

    p = rational_param(s6=1.0d0, s8=0.5d0, s9=0.0d0, &
        & a1=0.25d0, a2=4.0d0, alp=16.0d0)
    call read_param(p, s6, s8, s9)
end subroutine useparam
