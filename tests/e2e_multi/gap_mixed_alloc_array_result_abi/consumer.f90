subroutine run_consumer(ok)
   use native_mod, only : holder_t, init_holder, check_hess, touch_pad
   implicit none
   logical, intent(out) :: ok
   type(holder_t) :: h
   real(8), pointer :: p_hess(:,:)
   real(8), pointer :: p_dip(:,:)
   logical :: ok_h1, ok_s1, ok_h2, ok_s2

   interface
      subroutine step_fetch(h, p_hess, p_dip, ok)
         use native_mod, only : holder_t
         type(holder_t), intent(in) :: h
         real(8), pointer, intent(out) :: p_hess(:,:)
         real(8), pointer, intent(out) :: p_dip(:,:)
         logical, intent(out) :: ok
      end subroutine step_fetch
      subroutine step_scale(p_dip, ok)
         real(8), pointer, intent(in) :: p_dip(:,:)
         logical, intent(out) :: ok
      end subroutine step_scale
   end interface

   p_hess => null()
   p_dip => null()
   ok_h1 = .false.
   ok_s1 = .false.
   ok_h2 = .false.
   ok_s2 = .false.

   call init_holder(h, 36, 36, 3, 36)
   call step_fetch(h, p_hess, p_dip, ok_h1)
   call touch_pad()
   call step_scale(p_dip, ok_s1)
   call touch_pad()
   call step_scale(p_dip, ok_s2)
   call check_hess(p_hess, 36, 36, ok_h2)

   ok = ok_h1 .and. ok_s1 .and. ok_s2 .and. ok_h2
   deallocate(h%hess, h%dip)
end subroutine run_consumer

subroutine step_fetch(h, p_hess, p_dip, ok)
   use native_mod, only : holder_t, get_mat_ptrs, check_hess
   implicit none
   type(holder_t), intent(in) :: h
   real(8), pointer, intent(out) :: p_hess(:,:)
   real(8), pointer, intent(out) :: p_dip(:,:)
   logical, intent(out) :: ok

   call get_mat_ptrs(h, p_hess, p_dip)
   call check_hess(p_hess, 36, 36, ok)
end subroutine step_fetch

subroutine step_scale(p_dip, ok)
   use native_mod, only : scale_mat, check_scaled
   implicit none
   real(8), pointer, intent(in) :: p_dip(:,:)
   logical, intent(out) :: ok

   call check_scaled(scale_mat(p_dip), 3, 36, ok)
end subroutine step_scale
