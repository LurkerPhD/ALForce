program gap_mixed_optional_unalloc_array_present
   use m_callee, only : check_opt
   implicit none
   real(8), allocatable :: a(:)
   integer :: f1, f2

   call check_opt(a, f1)
   allocate(a(2))
   a = [1.0d0, 2.0d0]
   call check_opt(a, f2)

   write(*, '(A,I0,1X,I0)') 'RESULT: ', f1, f2
   if (f1 /= 0 .or. f2 /= 1) stop 1
end program gap_mixed_optional_unalloc_array_present
