! gap_empty_abstract_parent_cross_file_layout — the concrete extension, in a
! DIFFERENT source file from its empty abstract parent.
!
! Source: benchmark/027-dftd4/dftd4/src/dftd4/damping/rational.f90
!         (type, extends(damping_param) :: rational_damping_param)
! Prod cycle: test/unit/test_periodic.f90 (DIFF: dispersion energies wrong)
!
! gfortran gives the empty parent 0 bytes, so s6 sits at offset 8*0 = 0.
! Because mod_base and mod_param are separate conversion units, the generated
! header for mod_param cannot see mod_base's emitted struct is empty and
! embeds `struct base_param base_param;` WITHOUT F2C_NO_UNIQUE_ADDRESS: C++
! gives it 1 byte padded to 8, shifting every real(8) component by 8 bytes
! relative to the native Fortran record.  A converted consumer constructing
! rational_param and handing it to native Fortran read_param makes the
! native callee read s6=0, s8=s6, s9=s8, ...
module mod_param
    use mod_base, only : base_param
    implicit none
    private
    public :: rational_param, read_param

    type, extends(base_param) :: rational_param
        real(8) :: s6 = 1.0d0
        real(8) :: s8 = 0.0d0
        real(8) :: s9 = 1.0d0
        real(8) :: a1 = 0.0d0
        real(8) :: a2 = 0.0d0
        real(8) :: alp = 16.0d0
    contains
        procedure :: describe => describe_rational
    end type rational_param

contains

    subroutine describe_rational(self)
        class(rational_param), intent(in) :: self
        if (self%alp < 0.0d0) then
            continue
        end if
    end subroutine describe_rational

    subroutine read_param(p, s6, s8, s9)
        type(rational_param), intent(in) :: p
        real(8), intent(out) :: s6, s8, s9
        s6 = p%s6
        s8 = p%s8
        s9 = p%s9
    end subroutine read_param

end module mod_param
