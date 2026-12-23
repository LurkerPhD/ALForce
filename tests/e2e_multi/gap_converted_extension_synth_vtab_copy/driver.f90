! gap_converted_extension_synth_vtab_copy — Fortran driver (never converted).
program driver
   implicit none
   integer :: cloned_sum, orig_sum

   call run_test(cloned_sum, orig_sum)
   write(*, '(A,1X,I0,1X,I0)') 'RESULT:', cloned_sum, orig_sum
   if (cloned_sum == 60 .and. orig_sum == 60) then
      write(*, '(A)') 'PASS'
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program driver
