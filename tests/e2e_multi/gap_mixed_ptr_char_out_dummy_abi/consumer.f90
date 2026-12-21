subroutine run_consumer(ok, out_len)
   use native_mod, only : box
   implicit none
   integer, intent(out) :: ok
   integer, intent(out) :: out_len
   type(box) :: b
   character(len=:), pointer :: sval

   sval => null()
   call b%get_string(sval)
   if (associated(sval) .and. len(sval) == 5 .and. sval == "hello") then
      ok = 1
      out_len = len(sval)
   else
      ok = 0
      out_len = -1
   end if
end subroutine run_consumer
