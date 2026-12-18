! gap_converted_extension_synth_vtab_deferred_order — Fortran driver (never converted).
program driver
   implicit none
   integer :: out

   call run_test(out)
   write(*, '(A,1X,I0)') 'RESULT:', out
   if (out == 7) then
      write(*, '(A)') 'PASS'
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program driver
