! gap_absent_module_derived_type_member_variant — the USE'd module declaring the
! type.  NOT listed in f2c_convert.txt, exactly like the base gap test: the
! declaring module stays Fortran while its consumer is converted, which is the
! mandatory intermediate state of the EDD layering
! (scripts_v2/edd/dependency.py::producer_ready).
!
! The difference from the base test is the DISCRIMINATING AXIS: this module
! declares NO type-bound procedures.  The declared type is reached only through
! its COMPONENTS and through plain module procedures — the other instance of
! "member access on a derived type whose declaring module is absent", and the
! one whose native ABI alforce already models (a `type(t) :: self` dummy is a
! data pointer, so the generated call runs).
!
! The base test's type-bound form cannot be a working oracle for the absent
! module: gfortran REJECTS a `type(t)` passed-object dummy for `procedure ::
! b` ("Non-polymorphic passed-object dummy argument"), so its bindings can only
! be compiled as `class(t)` — a descriptor ABI alforce has no representation
! for (see tdd_log/gap_absent_module_derived_type_member_report.json).  This
! file keeps the absent-module shape and drops only the part that is a
! different, unimplemented feature.

module dtm_mod
    implicit none
    private
    public :: cell_t, dp, cell_init, cell_amount

    integer, parameter :: dp = kind(1.0d0)

    type :: cell_t
        integer  :: amount = 0
        real(dp) :: weight = 0.0_dp
    end type cell_t

contains

    subroutine cell_init(self, w)
        type(cell_t), intent(out) :: self
        real(dp), intent(in) :: w
        self%amount = 0
        self%weight = w
    end subroutine cell_init

    integer function cell_amount(self)
        type(cell_t), intent(in) :: self
        cell_amount = self%amount
    end function cell_amount

end module dtm_mod
