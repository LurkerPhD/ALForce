! gap_absent_module_derived_type_member — the USE'd module declaring the type
! Source: benchmarks/016-json-fortran/json-fortran/{src/json_value_module.F90,
!         src/json_file_module.F90} + test/jf_test_15.F90
! Prod cycle: test/jf_test_15  Failure: F2C_FAIL
!   (HIR gate: unit 'TEST_15' contains an untyped expression (HirMemberAccess):
!    ExprTypeResolutionPass left cpp_type=None)
!
! This module is NOT listed in f2c_convert.txt — it stays Fortran, exactly as
! the EDD layering requires: a MODULE producer may only be converted after
! every consumer has reached PASS (scripts_v2/edd/dependency.py::producer_ready),
! so "consumer already C++, declaring module still Fortran" is a mandatory
! intermediate state of the layering, not an artefact.

module dtm_mod
    implicit none
    private
    public :: cell_t, dp, cell_init

    integer, parameter :: dp = kind(1.0d0)

    type :: cell_t
        integer  :: amount = 0
        real(dp) :: weight = 0.0_dp
    contains
        procedure :: add_amount
        procedure :: scaled_weight
    end type cell_t

contains

    subroutine cell_init(self, w)
        type(cell_t), intent(out) :: self
        real(dp), intent(in) :: w
        self%amount = 0
        self%weight = w
    end subroutine cell_init

    subroutine add_amount(self, k)
        class(cell_t), intent(inout) :: self
        integer, intent(in) :: k
        self%amount = self%amount + k
    end subroutine add_amount

    function scaled_weight(self, f) result(w)
        class(cell_t), intent(in) :: self
        real(dp), intent(in) :: f
        real(dp) :: w
        w = self%weight * f
    end function scaled_weight

end module dtm_mod
