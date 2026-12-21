subroutine run_test(ok)
   use mod_types, only : elem_t, holder_t, check_holder
   implicit none
   logical, intent(out) :: ok
   type(elem_t), target :: elems(3)
   type(holder_t) :: h

   elems(1)%id = 1
   elems(1)%val = 10.0d0
   elems(2)%id = 2
   elems(2)%val = 20.0d0
   elems(3)%id = 3
   elems(3)%val = 30.0d0

   h%tag = 7
   h%ref => elems
   h%tail = 99

   call check_holder(h, 7, 3, 99, ok)
end subroutine run_test
