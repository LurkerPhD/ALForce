module conv_ext_mod
   use native_base_mod, only: base_t
   implicit none
   private
   public :: local_ext_t, local_ext_init

   type, extends(base_t) :: local_ext_t
      integer :: k = 37
      integer, allocatable :: vals(:)
   contains
      procedure :: eval => local_ext_eval
   end type local_ext_t

contains

   subroutine local_ext_init(self, k_val, vals)
      type(local_ext_t), intent(out) :: self
      integer, intent(in) :: k_val
      integer, intent(in) :: vals(:)

      self%k = k_val
      allocate(self%vals(size(vals)))
      self%vals = vals
   end subroutine local_ext_init

   subroutine local_ext_eval(self, out_k, out_alloc)
      class(local_ext_t), intent(in) :: self
      integer, intent(out) :: out_k
      logical, intent(out) :: out_alloc

      out_alloc = allocated(self%vals)
      if (out_alloc) then
         out_k = sum(self%vals)
      else
         out_k = self%k
      end if
   end subroutine local_ext_eval

end module conv_ext_mod

subroutine run_test(mold_k, mold_alloc, orig_k, orig_sum)
   use native_base_mod, only: check_mold
   use conv_ext_mod, only: local_ext_t, local_ext_init
   implicit none
   integer, intent(out) :: mold_k, orig_k, orig_sum
   logical, intent(out) :: mold_alloc
   type(local_ext_t) :: obj

   call local_ext_init(obj, 91, [10, 20, 30])
   call check_mold(obj, mold_k, mold_alloc)
   orig_k = obj%k
   orig_sum = sum(obj%vals)
end subroutine run_test
