program driver
   implicit none
   integer :: ok
   integer :: out_len

   ok = 0
   out_len = -1
   call run_consumer(ok, out_len)
   if (ok /= 1) stop 1
   print '(a,i0)', "PASS len=", out_len
end program driver
