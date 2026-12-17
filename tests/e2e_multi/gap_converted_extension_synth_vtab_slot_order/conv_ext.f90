! gap_converted_extension_synth_vtab_slot_order — converted unit.
!
! Defines an extension type of the native abstract base_t and implements both
! deferred bindings.  An object of this converted-only extension type is passed
! as a class(base_t) actual into the NATIVE run_dispatch, which dispatches
! `self%alpha(out)` through the class descriptor's _vptr.
!
! alforce synthesizes a gfortran vtable for the converted-only extension type
! (no native __vtab symbol exists for it).  Its slots come from the parent
! type's poly_bindings table in DECLARATION order [zeta, alpha, mid, beta],
! whereas gfortran's native vtable order for the same bindings is
! [beta, zeta, mid, alpha].  So the native `self%alpha` call reads slot 3,
! which in the synthetic table holds beta_impl, and computes the wrong result.
module conv_ext_mod
   use native_base_mod, only: base_t
   implicit none
   private
   public :: local_ext_t

   type, extends(base_t) :: local_ext_t
      integer :: extra = 0
   contains
      procedure :: zeta => zeta_impl
      procedure :: beta => beta_impl
   end type local_ext_t

contains

   subroutine zeta_impl(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 10
   end subroutine zeta_impl

   subroutine beta_impl(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 20
   end subroutine beta_impl

end module conv_ext_mod


subroutine run_test(out)
   use native_base_mod, only: run_dispatch
   use conv_ext_mod, only: local_ext_t
   implicit none
   integer, intent(out) :: out
   type(local_ext_t) :: obj
   obj%value = 4
   obj%extra = 3
   call run_dispatch(obj, out)
end subroutine run_test
