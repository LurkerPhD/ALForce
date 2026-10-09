! gap_absent_module_class_descriptor — the NATIVE (unconverted) module.
! Source: benchmarks/016-json-fortran/json-fortran/{src/json_value_module.F90,
!         src/json_file_module.F90} + test/jf_test_15.F90
! Prod cycle: test/jf_test_15
!
! This module is NOT listed in f2c_convert.txt — it stays Fortran.  Its type
! declares a TYPE-BOUND procedure whose passed-object dummy is `class(t)`,
! so a call `a%bump(k)` from a CONVERTED consumer crosses the mixed ABI: the
! native gfortran/ifort symbol expects the compiler's polymorphic DESCRIPTOR
! ({data, type_info}), not the object's address.
!
! This is the DISCRIMINATING axis against the proxy fix.  A fix that keys the
! descriptor on "the dummy is class(t)" ALONE — without asking whether the
! callee is native — passes this file's half and breaks the converted half
! (dtm_conv.f90), where both sides of the call are generated and the
! passed-object dummy is the flat data pointer.  The base case cannot see the
! difference because every binding it reaches lives in the absent module.

module dtm_native
    implicit none
    private
    public :: nt_t

    type :: nt_t
        integer :: n = 0
    contains
        procedure :: bump => n_bump
    end type nt_t

contains

    subroutine n_bump(self, k)
        class(nt_t), intent(inout) :: self
        integer, intent(in) :: k
        self%n = self%n + k
    end subroutine n_bump

end module dtm_native
