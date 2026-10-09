! gap_generic_binding_absent_module_type_variant — the USE'd module declaring
! the type is NOT part of the conversion set (same absent-module shape as
! gap_generic_binding_absent_module_type), and the type is reached through a
! GENERIC type-bound binding.
!
! DISCRIMINATING AXIS — why this variant exists.  The base test's generic
! `put` has two specifics whose dummies differ only in SCALAR kind
! (`put_real`/`put_int`), so a proxy fix that merely stops the reference from
! being untyped — selecting the FIRST specific, or exempting HirMemberAccess
! from the H008 gate — can still stumble onto the single specific the source
! happens to need at each of its two call sites.  Here the binding has THREE
! specifics that differ in ARITY AND IN DUMMY FORM:
!
!   add_vals(SELF, REAL(8) :: A(:), INTEGER :: N)   array + count
!   add_one (SELF, INTEGER :: K)                    one scalar, SELF+1 actual
!   add_txt (SELF, CHARACTER(*) :: S)               character + hidden length
!
! so the selection can only be made from the ACTUALS' resolved types (the
! assumed-shape array is an ABI descriptor, the character actual carries a
! hidden length slot).  A proxy that picks the first specific dispatches all
! three calls to `add_vals` — a different arity and a descriptor ABI — and the
! variant then FAILS to build or DIFFs; a proxy that exempts the untyped
! member access produces no dispatch at all and likewise fails.  Only
! resolving the native dummies' types (the root cause fixed in
! src/passes/module_use_pass.py) selects the correct specific for each call.
!
! This file lives under include/ and is NOT listed in f2c_convert.txt, so it
! stays Fortran while remaining visible to `use` resolution — exactly as the
! EDD layering requires (scripts_v2/edd/dependency.py::producer_ready), so
! "consumer already C++, declaring module still Fortran" is a mandatory
! intermediate state, not an artefact.

module vga_mod
    implicit none
    private
    public :: acc_t

    type :: acc_t
        real(8) :: sum  = 0.0d0
        integer :: last = 0
    contains
        procedure :: add_vals
        procedure :: add_one
        procedure :: add_txt
        generic, public :: accum => add_vals, add_one, add_txt
    end type acc_t

contains

    subroutine add_vals(self, a, n)
        class(acc_t), intent(inout) :: self
        real(8), intent(in) :: a(:)
        integer, intent(in) :: n
        integer :: i
        do i = 1, n
            self%sum = self%sum + a(i)
        end do
        self%last = n
    end subroutine add_vals

    subroutine add_one(self, k)
        class(acc_t), intent(inout) :: self
        integer, intent(in) :: k
        self%sum = self%sum + real(k, 8)
        self%last = k
    end subroutine add_one

    subroutine add_txt(self, s)
        class(acc_t), intent(inout) :: self
        character(len=*), intent(in) :: s
        self%last = len_trim(s)
    end subroutine add_txt

end module vga_mod
