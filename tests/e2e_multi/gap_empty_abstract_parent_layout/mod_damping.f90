! gap_empty_abstract_parent_layout — native module declaring an abstract parent
! type whose component part is EMPTY, plus a concrete extension holding
! real(8) components.
!
! Source: benchmark/027-dftd4/dftd4/src/dftd4/damping.f90
!         (type, abstract :: damping_param, no components) and
!         benchmark/027-dftd4/dftd4/src/dftd4/damping/rational.f90
!         (type, extends(damping_param) :: rational_damping_param)
! Prod cycle: test/unit/test_periodic.f90 (DIFF: all dispersion energies wrong)
!
! gfortran lays out an empty abstract parent as ZERO bytes: rational_param
! has storage_size 48 and s6 sits at offset 0.  alforce's generated C++
! header embeds the empty parent as a struct member (`struct damping_param
! {}`), whose C++ size is 1 (padded to 8 before the first real(8)), so every
! component of the derived struct is shifted by 8 bytes relative to the
! native record.  A converted unit that constructs the parameter and passes
! it to native Fortran makes the native callee read the wrong offsets
! (s6 reads the zero-initialized empty parent byte, s8 reads s6, ...).
module mod_damping
    implicit none
    private
    public :: base_param, rational_param, read_param

    type, abstract :: base_param
    contains
        procedure(describe_iface), deferred :: describe
    end type base_param

    abstract interface
        subroutine describe_iface(self)
            import :: base_param
            class(base_param), intent(in) :: self
        end subroutine describe_iface
    end interface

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

end module mod_damping
