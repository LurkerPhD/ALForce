! gap_mixed_optional_alloc_char_out_dummy_abi — Fortran driver (never converted).
! Verifies C++ -> native Fortran OPTIONAL deferred-length ALLOCATABLE CHARACTER dummy ABI.
program gap_mixed_optional_alloc_char_out_dummy_abi
   implicit none
   integer :: ok

   ok = 0
   call run_consumer(ok)

   write(*, '(A,1X,I0)') 'RESULT:', ok
   if (ok == 1) then
      write(*, '(A)') 'PASS'
   else
      write(*, '(A)') 'FAIL'
      stop 1
   end if
end program gap_mixed_optional_alloc_char_out_dummy_abi
