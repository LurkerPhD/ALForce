! gap_converted_extension_native_vtab_dispatch — converted unit.
!
! Defines an extension type of the native abstract base_t and overrides the
! deferred type-bound procedure compute.  An object of this converted-only
! extension type is passed as a class(base_t) actual into the NATIVE
! run_dispatch, which dispatches `self%compute` through the class descriptor's
! second word (_vptr).
!
! Because the extension type is defined in a converted unit, no native
! compiler emits its gfortran `__vtab_conv_ext_mod_Local_ext_t` symbol; the
! weak extern resolves to NULL, so f2c's runtime stores its own poly_type*
! token in the descriptor's _vptr slot.  The native callee interprets it as a
! gfortran vtable and jumps into non-code (SIGSEGV).
!
! Fortran: PASS (RESULT: 7)
! alforce: FAIL (SIGSEGV in native dispatch)
module conv_ext_mod
   use native_base_mod, only: base_t
   implicit none
   private
   public :: local_ext_t

   type, extends(base_t) :: local_ext_t
      integer :: extra = 0
   contains
      procedure :: compute => compute_local
   end type local_ext_t

contains

   subroutine compute_local(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out
      out = self%value + self%extra
   end subroutine compute_local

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
