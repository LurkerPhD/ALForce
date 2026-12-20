program driver
   implicit none
   logical :: ok

   call run_test(ok)
   if (ok) then
      print *, 'PASS'
   else
      print *, 'FAIL'
      error stop 1
   end if
end program driver
