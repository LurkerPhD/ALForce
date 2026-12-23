! gap_converted_extension_synth_vtab_copy — converted unit.
! Models test/src/dftbp/api/testers/extchargepotgen.f90: an extension of the
! native abstract base type carrying allocatable array components.
module conv_ext_mod
   use native_base_mod, only: base_t
   implicit none
   private
   public :: local_ext_t, local_ext_init

   type, extends(base_t) :: local_ext_t
      integer, allocatable :: vals(:)
   contains
      procedure :: eval => local_ext_eval
   end type local_ext_t

contains

   subroutine local_ext_init(self, vals)
      type(local_ext_t), intent(out) :: self
      integer, intent(in) :: vals(:)

      allocate(self%vals(size(vals)))
      self%vals = vals
   end subroutine local_ext_init

   subroutine local_ext_eval(self, out)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out

      out = sum(self%vals)
   end subroutine local_ext_eval

end module conv_ext_mod

subroutine run_test(cloned_sum, orig_sum)
   use native_base_mod, only: clone_and_eval
   use conv_ext_mod, only: local_ext_t, local_ext_init
   implicit none
   integer, intent(out) :: cloned_sum, orig_sum
   type(local_ext_t) :: obj

   call local_ext_init(obj, [10, 20, 30])
   call clone_and_eval(obj, cloned_sum)
   orig_sum = sum(obj%vals)
end subroutine run_test
