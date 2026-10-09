! gap_absent_module_class_descriptor — the OTHER CONVERTED unit.
!
! Same shape as dtm_native.f90 (a type-bound procedure whose passed-object
! dummy is `class(t)`), but THIS module IS converted (listed in
! f2c_convert.txt).  Both sides of `b%bump(5)` are therefore generated: the
! consumer passes the object's address and the generated callee dereferences
! it as a plain `type(ct_t)` reference — the flat void* ABI both halves agree
! on.
!
! This is the half that kills the "class(t) means descriptor, always" proxy:
! sending a C++ {data, type_info} wrapper here would make the generated
! callee read the object's first eight bytes as the object's address.

module dtm_conv
    implicit none
    private
    public :: ct_t

    type :: ct_t
        integer :: n = 0
    contains
        procedure :: bump => c_bump
    end type ct_t

contains

    subroutine c_bump(self, k)
        class(ct_t), intent(inout) :: self
        integer, intent(in) :: k
        self%n = self%n + 2 * k
    end subroutine c_bump

end module dtm_conv
