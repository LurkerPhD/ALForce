module m_assoc_shadow_tbp
   implicit none
   type :: inner_t
      integer :: val = 0
   contains
      procedure :: get_label
   end type inner_t

   type :: outer_t
      type(inner_t) :: ptr
   end type outer_t
contains
   subroutine get_label(self, idx, out_val)
      class(inner_t), intent(in) :: self
      integer, intent(in) :: idx
      integer, intent(out) :: out_val
      out_val = self%val + idx
   end subroutine get_label

   subroutine run_test(d, idx, out_val)
      type(outer_t), pointer :: d
      integer, intent(in) :: idx
      integer, intent(out) :: out_val
      associate(d => d%ptr)
         call d%get_label(idx, out_val)
      end associate
   end subroutine run_test
end module m_assoc_shadow_tbp

program main
   use m_assoc_shadow_tbp, only : outer_t, run_test
   implicit none
   type(outer_t), target :: obj
   type(outer_t), pointer :: p
   integer :: out_val

   p => obj
   p%ptr%val = 42
   call run_test(p, 1, out_val)
   print *, out_val
end program main
