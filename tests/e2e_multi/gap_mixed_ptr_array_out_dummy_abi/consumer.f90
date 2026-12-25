subroutine run_consumer(ok)
   use native_mod, only : holder_t, init_holder, get_mat_ptr, check_mat, &
      check_mat_ptr, check_target_value
   implicit none
   logical, intent(out) :: ok
   type(holder_t) :: h
   real(8), pointer :: pmat(:,:)
   logical :: ok_shape, ok_ptr, ok_alias

   pmat => null()
   call init_holder(h, 3, 2)
   call get_mat_ptr(h, pmat)
   call check_mat(pmat, 3, 2, ok_shape)
   call check_mat_ptr(pmat, 3, 2, ok_ptr)
   ok_alias = .false.
   if (ok_shape .and. ok_ptr .and. associated(pmat)) then
      pmat(2, 2) = 99.0d0
      call check_target_value(h, 2, 2, 99.0d0, ok_alias)
   end if
   ok = ok_shape .and. ok_ptr .and. ok_alias
   deallocate(h%mat)
end subroutine run_consumer
