! gap_empty_abstract_parent_cross_file_layout — module defining the abstract
! parent type with an EMPTY component part, in its OWN source file.
!
! Source: benchmark/027-dftd4/dftd4/src/dftd4/damping.f90
!         (type, abstract :: damping_param, no components)
! Prod cycle: test/unit/test_periodic.f90 (DIFF: dispersion energies wrong)
!
! The parent lives in a separate file from its extension, so when the whole
! corpus is converted in one pipeline run each file gets its own generated
! header.  The empty parent's zero size must be visible across that TU split.
module mod_base
    implicit none
    private
    public :: base_param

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
end module mod_base
