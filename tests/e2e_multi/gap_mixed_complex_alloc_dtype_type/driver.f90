program driver
   implicit none
   logical :: ok

   ok = .false.
   call run_producer(ok)
   if (.not. ok) then
      print '(a)', 'FAIL'
      stop 1
   end if
   print '(a)', 'PASS'
end program driver
