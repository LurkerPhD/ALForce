module native_base_mod
   implicit none
   private
   public :: base_t, check_mold

   type, abstract :: base_t
   contains
      procedure(eval_iface), deferred :: eval
   end type base_t

   abstract interface
      subroutine eval_iface(self, out_k, out_alloc)
         import :: base_t
         class(base_t), intent(in) :: self
         integer, intent(out) :: out_k
         logical, intent(out) :: out_alloc
      end subroutine eval_iface
   end interface

contains

   subroutine check_mold(src, out_k, out_alloc)
      class(base_t), intent(in) :: src
      integer, intent(out) :: out_k
      logical, intent(out) :: out_alloc
      class(base_t), allocatable :: copy

      allocate(copy, mold=src)
      call copy%eval(out_k, out_alloc)
      deallocate(copy)
   end subroutine check_mold

end module native_base_mod
