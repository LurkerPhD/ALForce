! gap_generic_binding_absent_module_type_splitdim_variant — the USE'd module
! declaring the type is NOT in the conversion set (same absent-module shape as
! gap_generic_binding_absent_module_type), and the type is reached through a
! GENERIC type-bound binding.
!
! DISCRIMINATING AXIS — why this variant exists.  The generic `feed` names two
! specifics that share an ARITY and whose non-object dummies are the SAME
! element type (REAL(8)) and the same kind, differing only in RANK:
!
!   take_arr   (SELF, REAL(8) :: A(4), INTEGER :: N)   rank-1 array
!   take_scalar(SELF, REAL(8) :: X,   INTEGER :: N)     scalar
!
! The array dummy is written in the F77 SPLIT form — a separate
! ``dimension A(4)`` statement, with only ``real(8) :: A`` on the type line.
! That detail is the whole point: the array-ness lives on the SYMBOL TABLE
! entry (the DIMENSION statement), not on the type declaration line, so the
! specific can be matched against a scalar actual ONLY if the derivation
! actually populated ``global_symbols`` before resolving the dummies.
!
! A shallow fix that runs ``ParamTypeResolutionPass`` on the derivation
! context WITHOUT the pass that fills ``global_symbols`` (SymbolCollectorPass)
! resolves every dummy through the last-resort IMPLICIT-typing rule: the
! array dummy is typed as a single ``f2c_r8``, so the scalar actual
! ``2.5d0`` then "matches" ``take_arr`` and the reference is emitted as a
! rank-1 array call — a wrong dispatch that is silently accepted (no H008,
! because the wrong specific gives it a type).  gfortran runs ``take_scalar``
! for this source.  Only satisfying the resolver's declared prerequisites
! selects the right specific.
!
! This file lives under include/ and is NOT listed in f2c_convert.txt, so it
! stays Fortran while remaining visible to `use` resolution — exactly as the
! EDD layering requires (scripts_v2/edd/dependency.py::producer_ready).

module sdm_mod
    implicit none
    private
    public :: bag_t

    type :: bag_t
        real(8) :: total = 0.0d0
    contains
        procedure :: take_arr
        procedure :: take_scalar
        generic, public :: feed => take_arr, take_scalar
    end type bag_t

contains

    subroutine take_arr(self, a, n)
        class(bag_t), intent(inout) :: self
        real(8) :: a
        dimension a(4)
        integer, intent(in) :: n
        integer :: i
        do i = 1, n
            self%total = self%total + a(i)
        end do
    end subroutine take_arr

    subroutine take_scalar(self, x, n)
        class(bag_t), intent(inout) :: self
        real(8), intent(in) :: x
        integer, intent(in) :: n
        self%total = self%total + x * real(n, 8)
    end subroutine take_scalar

end module sdm_mod
