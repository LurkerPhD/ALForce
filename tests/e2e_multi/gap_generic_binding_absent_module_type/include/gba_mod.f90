! gap_generic_binding_absent_module_type — the USE'd module declaring the type
! is NOT part of the conversion set, and the consumer reaches the type through
! a GENERIC type-bound binding.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90
!   `call json%print(p,int(error_unit,IK))` is a GENERIC type-bound reference
!   ('print' is declared `generic,public :: print => json_print_to_console, ...`
!   on json_core), and json_core is declared in src/json_value_module.F90 —
!   absent from that cycle's conversion set.
! Prod cycle: test/jf_test_17   Failure: F2C_FAIL
!   (HIR gate: unit 'TEST_17' contains an untyped expression (HirMemberAccess):
!    ExprTypeResolutionPass left cpp_type=None)
!
! This file lives under include/ and is NOT listed in f2c_convert.txt, so it
! stays Fortran while remaining visible to `use` resolution — exactly as the
! EDD layering requires: a MODULE producer may only be converted after every
! consumer has reached PASS (scripts_v2/edd/dependency.py::producer_ready), so
! "consumer already C++, declaring module still Fortran" is a mandatory
! intermediate state of the layering, not an artefact.

module gba_mod
    implicit none
    private
    public :: box_t, dp

    integer, parameter :: dp = kind(1.0d0)

    type :: box_t
        real(dp) :: value = 0.0_dp
    contains
        procedure :: put_real
        procedure :: put_int
        generic, public :: put => put_real, put_int
        procedure :: get_value
    end type box_t

contains

    subroutine put_real(self, v)
        class(box_t), intent(inout) :: self
        real(dp), intent(in) :: v
        self%value = v
    end subroutine put_real

    subroutine put_int(self, k)
        class(box_t), intent(inout) :: self
        integer, intent(in) :: k
        self%value = real(k, dp)
    end subroutine put_int

    function get_value(self) result(v)
        class(box_t), intent(in) :: self
        real(dp) :: v
        v = self%value
    end function get_value

end module gba_mod
