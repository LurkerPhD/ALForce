program driver
   implicit none
   integer :: mold_k, orig_k, orig_sum
   logical :: mold_alloc

   call run_test(mold_k, mold_alloc, orig_k, orig_sum)
   write(*, '(A,1X,I0,1X,L1,1X,I0,1X,I0)') 'RESULT:', mold_k, mold_alloc, orig_k, orig_sum
   if (mold_k == 37 .and. .not. mold_alloc .and. orig_k == 91 .and. orig_sum == 60) then
      write(*, '(A)') 'PASS'
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program driver
