! gap_converted_extension_synth_vtab_deferred_order — converted unit.
!
! Defines an extension type of the native abstract base_t implementing all
! three deferred bindings with distinct results.  A concrete local_ext_t is
! passed as a class(base_t) actual into the NATIVE run_dispatch, which
! dispatches `self%update(out)` through the class descriptor's _vptr.
!
! gfortran's vtable slot for `update` is slot 3 (after get_y, solve, local).
! alforce's synthetic vtable cannot resolve the deferred slots from the
! parent's native vtable (only solve/local carry addresses), so it falls back
! to declaration order in the remaining slots: [update, solve, local, get_x,
! get_y].  Slot 3 there holds get_x, so native dispatch runs get_x instead of
! update and returns the wrong value (14 instead of 7).
module conv_ext_mod
   use native_base_mod, only: base_t
   implicit none
   private
   public :: local_ext_t

   type, extends(base_t) :: local_ext_t
      integer :: extra = 0
   contains
      procedure :: update => update_impl
      procedure :: get_x => get_x_impl
      procedure :: get_y => get_y_impl
   end type local_ext_t

contains

   subroutine update_impl(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 3
   end subroutine update_impl

   subroutine get_x_impl(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 10
   end subroutine get_x_impl

   subroutine get_y_impl(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + 20
   end subroutine get_y_impl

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
